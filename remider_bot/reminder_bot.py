import re
import asyncio
import random
import os
import threading
import pytz
import logging
from datetime import datetime, timedelta
from http.server import HTTPServer, BaseHTTPRequestHandler
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import Conflict
from telegram.ext import (
    ApplicationBuilder,
    MessageHandler,
    CommandHandler,
    CallbackQueryHandler,
    filters,
    ContextTypes,
)

# Configure logging for Render console output
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Environment & Timezone Configuration
TOKEN = os.environ.get("TOKEN")
TZ = pytz.timezone("Asia/Phnom_Penh")

# Day mapping for parsing weekday names
DAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2,
    "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6
}

DAYS_KH = {
    "ច័ន្ទ": 0, "អង្គារ": 1, "ពុធ": 2,
    "ព្រហស្បតិ៍": 3, "សុក្រ": 4, "សៅរ៍": 5, "អាទិត្យ": 6
}

# Category emoji mappings
CATEGORIES = {
    "school": "🎓", "work": "💼", "personal": "👤",
    "health": "💊", "shopping": "🛒", "other": "📌"
}

CATEGORIES_KH = {
    "school": "🎓 សាលា", "work": "💼 ការងារ", "personal": "👤 ផ្ទាល់ខ្លួន",
    "health": "💊 សុខភាព", "shopping": "🛒 ទិញឥវ៉ាន់", "other": "📌 ផ្សេងៗ"
}

# Global In-Memory Data Stores
user_reminders = {}
reminder_counter = {}
user_lang = {}

# ---------------------------------------------------------------------------
# 1. HTTP Server for Render Health Checks
# ---------------------------------------------------------------------------
class HealthCheckHandler(BaseHTTPRequestHandler):
    """Simple HTTP server handler to satisfy Render web service health checks."""
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot is running!")

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, format, *args):
        pass

def run_server():
    """Starts the HTTP server on the dynamic port assigned by Render."""
    port = int(os.environ.get("PORT", 8080))
    server = HTTPServer(("0.0.0.0", port), HealthCheckHandler)
    server.serve_forever()

# ---------------------------------------------------------------------------
# 2. Time & Parsing Helper Functions
# ---------------------------------------------------------------------------
def now():
    """Returns the current timezone-aware datetime."""
    return datetime.now(TZ)

def detect_language(text):
    """Detects Khmer script characters in input string."""
    khmer_chars = re.findall(r'[\u1780-\u17FF]', text)
    return "kh" if len(khmer_chars) > 2 else "en"

def get_next_weekday(target_day):
    """Calculates the date for the next target weekday."""
    today = now()
    days_ahead = target_day - today.weekday()
    if days_ahead <= 0:
        days_ahead += 7
    return today + timedelta(days=days_ahead)

def parse_time_smart(text, lang="en"):
    """Parses English and Khmer time strings into a future datetime object."""
    text_lower = text.lower().strip()

    # English: "in X hours/minutes"
    match = re.search(r"in (\d+)\s*(hour|hr|minute|min)s?", text_lower)
    if match:
        amount = int(match.group(1))
        unit = match.group(2)
        if "hour" in unit or "hr" in unit:
            return now() + timedelta(hours=amount)
        return now() + timedelta(minutes=amount)

    # Khmer: "ក្នុងរយៈពេល X ម៉ោង/នាទី"
    match = re.search(r"ក្នុងរយៈពេល\s*(\d+)\s*(ម៉ោង|នាទី)", text)
    if match:
        amount = int(match.group(1))
        unit = match.group(2)
        if "ម៉ោង" in unit:
            return now() + timedelta(hours=amount)
        return now() + timedelta(minutes=amount)

    # Khmer date time: "ថ្ងៃស្អែក នៅម៉ោង X"
    match = re.search(r"ថ្ងៃស្អែក\s*នៅម៉ោង\s*(\d{1,2})(?::(\d{2}))?\s*(ព្រឹក|ល្ងាច|យប់)?", text)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        period = match.group(3)
        if period and period in ["ល្ងាច", "យប់"] and hour < 12:
            hour += 12
        return (now() + timedelta(days=1)).replace(hour=hour, minute=minute, second=0, microsecond=0)

    # Khmer date time: "ថ្ងៃនេះ/យប់នេះ នៅម៉ោង X"
    match = re.search(r"(?:ថ្ងៃនេះ|យប់នេះ)\s*នៅម៉ោង\s*(\d{1,2})(?::(\d{2}))?\s*(ព្រឹក|ល្ងាច|យប់)?", text)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        period = match.group(3)
        if period and period in ["ល្ងាច", "យប់"] and hour < 12:
            hour += 12
        remind_at = now().replace(hour=hour, minute=minute, second=0, microsecond=0)
        if remind_at <= now():
            remind_at += timedelta(days=1)
        return remind_at

    # Khmer days: "ថ្ងៃច័ន្ទ នៅម៉ោង X"
    for day_kh, day_num in DAYS_KH.items():
        match = re.search(rf"ថ្ងៃ{day_kh}\s*នៅម៉ោង\s*(\d{{1,2}})(?::(\d{{2}}))?\s*(ព្រឹក|ល្ងាច|យប់)?", text)
        if match:
            hour = int(match.group(1))
            minute = int(match.group(2) or 0)
            period = match.group(3)
            if period and period in ["ល្ងាច", "យប់"] and hour < 12:
                hour += 12
            return get_next_weekday(day_num).replace(hour=hour, minute=minute, second=0, microsecond=0)

    # Khmer attached time: "នៅម៉ោង 6ល្ងាច", "6:45ល្ងាច", "6ល្ងាច", "6ព្រឹក"
    match = re.search(r"(?:នៅម៉ោង)?\s*(\d{1,2})(?::(\d{2}))?\s*(ព្រឹក|ល្ងាច|យប់)", text)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        period = match.group(3)
        if period in ["ល្ងាច", "យប់"] and hour < 12:
            hour += 12
        elif period == "ព្រឹក" and hour == 12:
            hour = 0

        remind_at = now().replace(hour=hour, minute=minute, second=0, microsecond=0)
        if remind_at <= now():
            remind_at += timedelta(days=1)
        return remind_at

    # English: "tomorrow at X"
    match = re.search(r"tomorrow\s+at\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", text_lower)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        period = match.group(3)
        if period and period == "pm" and hour != 12:
            hour += 12
        elif period and period == "am" and hour == 12:
            hour = 0
        return (now() + timedelta(days=1)).replace(hour=hour, minute=minute, second=0, microsecond=0)

    # English: "tonight/today at X"
    match = re.search(r"(?:tonight|today)\s+at\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", text_lower)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        period = match.group(3)
        if period and period == "pm" and hour != 12:
            hour += 12
        elif period and period == "am" and hour == 12:
            hour = 0
        remind_at = now().replace(hour=hour, minute=minute, second=0, microsecond=0)
        if remind_at <= now():
            remind_at += timedelta(days=1)
        return remind_at

    # English days: "on Monday at X"
    day_match = re.search(
        r"(?:on\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\s+at\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?",
        text_lower
    )
    if day_match:
        day_name = day_match.group(1)
        hour = int(day_match.group(2))
        minute = int(day_match.group(3) or 0)
        period = day_match.group(4)
        if period and period == "pm" and hour != 12:
            hour += 12
        elif period and period == "am" and hour == 12:
            hour = 0
        return get_next_weekday(DAYS[day_name]).replace(hour=hour, minute=minute, second=0, microsecond=0)

    # Standard English time parsing: "at 6pm", "6:45pm", "6pm"
    match = re.search(r"(?:at)?\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)", text_lower)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        period = match.group(3)
        if period == "pm" and hour != 12:
            hour += 12
        elif period == "am" and hour == 12:
            hour = 0

        remind_at = now().replace(hour=hour, minute=minute, second=0, microsecond=0)
        if remind_at <= now():
            remind_at += timedelta(days=1)
        return remind_at

    # Generic numbers fallback (e.g. "at 18:00" or "នៅម៉ោង 18")
    match = re.search(r"(?:at|នៅម៉ោង)\s*(\d{1,2})(?::(\d{2}))?", text_lower)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        remind_at = now().replace(hour=hour, minute=minute, second=0, microsecond=0)
        if remind_at <= now():
            remind_at += timedelta(days=1)
        return remind_at

    return None

def detect_category(text):
    """Categorizes reminders based on keywords."""
    text = text.lower()
    if any(w in text for w in ["class", "homework", "school", "study", "exam", "assignment", "teacher", "សាលា", "មេរៀន", "កិច្ចការ", "ប្រឡង", "គ្រូ"]):
        return "school"
    if any(w in text for w in ["work", "meeting", "boss", "office", "deadline", "project", "ការងារ", "កិច្ចប្រជុំ", "អតិថិជន"]):
        return "work"
    if any(w in text for w in ["doctor", "medicine", "health", "gym", "workout", "ពេទ្យ", "ថ្នាំ", "សុខភាព", "ហាត់ប្រាណ"]):
        return "health"
    if any(w in text for w in ["buy", "shop", "store", "grocery", "ទិញ", "ផ្សារ", "ហាង"]):
        return "shopping"
    return "personal"

# ---------------------------------------------------------------------------
# 3. Confirmation & Message Formatting
# ---------------------------------------------------------------------------
def cool_confirm(remind_at, category, lang="en"):
    emoji = CATEGORIES.get(category, "📌")
    day_name = remind_at.strftime("%A")
    time_str = remind_at.strftime("%I:%M %p")
    date_str = remind_at.strftime("%B %d")

    if lang == "kh":
        cat_kh = CATEGORIES_KH.get(category, "📌 ផ្សេងៗ")
        responses = [
            f"⚡ *បានកំណត់រួចហើយ!* {emoji}\nខ្ញុំនឹងរំលឹកអ្នកនៅថ្ងៃ *{day_name}, {date_str}* នៅម៉ោង *{time_str}*\nប្រភេទ: *{cat_kh}*\nខ្ញុំមិនភ្លេចទេ 🐘",
            f"🎯 *រួចរាល់ហើយ!* {emoji}\nខ្ញុំនឹងជូនដំណឹងអ្នកនៅថ្ងៃ *{day_name}* ម៉ោង *{time_str}*\nប្រភេទ: *{cat_kh}* 😎",
            f"🚀 *បានទទួលហើយ!* {emoji}\nរំលឹកត្រូវបានកំណត់សម្រាប់ *{day_name}, {date_str}* ម៉ោង *{time_str}*\nប្រភេទ: *{cat_kh}* 💪",
            f"✨ *យល់ព្រមហើយ!* {emoji}\nខ្ញុំនឹង ping អ្នកនៅថ្ងៃ *{day_name}* ម៉ោង *{time_str}*\nប្រភេទ: *{cat_kh}* 🔥",
        ]
    else:
        responses = [
            f"⚡ *LOCKED IN!* {emoji}\nReminder set for *{day_name}, {date_str}* at *{time_str}*\nCategory: *{category.title()}*\nI never forget 🐘",
            f"🎯 *BOOM! Done!* {emoji}\nI'll hit you up on *{day_name}* at *{time_str}* sharp!\nCategory: *{category.title()}* — Go relax 😎",
            f"🚀 *We're all set!* {emoji}\nReminder locked for *{day_name}, {date_str}* at *{time_str}*\nCategory: *{category.title()}* 💪",
            f"✨ *Consider it done!* {emoji}\nPinging you on *{day_name}* at *{time_str}*\nCategory: *{category.title()}* 🔥",
        ]
    return random.choice(responses)

def cool_reminder_fired(text, category="personal", lang="en"):
    emoji = CATEGORIES.get(category, "📌")
    if lang == "kh":
        responses = [
            f"🔔 *អូ! ដល់ម៉ោងហើយ!* {emoji}\n\nអ្នកបានសុំឱ្យខ្ញុំរំលឹក:\n_{text}_\n\nទៅធ្វើវាឥឡូវនេះ! 💪",
            f"⏰ *ដល់ម៉ោងហើយ!* {emoji}\n\nការរំលឹក:\n_{text}_\n\nអ្នកធ្វើបាន! 🚀",
            f"👋 *សួស្តី! ចាំអ្នកស្អែក!* {emoji}\n\nកុំភ្លេច:\n_{text}_\n\nខ្ញុំបានធ្វើការរបស់ខ្ញុំហើយ 😄",
            f"🚨 *ម៉ោងរំលឹកមកដល់!* {emoji}\n\n_{text}_\n\nអ្នកកំណត់វាដោយមានហេតុផល — ទៅធ្វើ! 🔥",
        ]
    else:
        responses = [
            f"🔔 *HEY! Wake up!* {emoji}\n\nYou asked me to remind you:\n_{text}_\n\nNow go get it done! 💪",
            f"⏰ *DING DING DING!* {emoji}\n\nReminder:\n_{text}_\n\nYou got this! 🚀",
            f"👋 *Psst... hey you!* {emoji}\n\nDon't forget:\n_{text}_\n\nI did my job, now do yours 😄",
            f"🚨 *REMINDER TIME!* {emoji}\n\n_{text}_\n\nYou set this for a reason — go do it! 🔥",
        ]
    return random.choice(responses)

def add_reminder(chat_id, text, remind_at, task, category="personal", media=None, lang="en"):
    if chat_id not in user_reminders:
        user_reminders[chat_id] = {}
        reminder_counter[chat_id] = 0
    reminder_counter[chat_id] += 1
    rid = reminder_counter[chat_id]
    user_reminders[chat_id][rid] = {
        "id": rid,
        "text": text,
        "time": remind_at,
        "task": task,
        "category": category,
        "media": media,
        "lang": lang
    }
    return rid

def remove_reminder(chat_id, rid):
    if chat_id in user_reminders and rid in user_reminders[chat_id]:
        r = user_reminders[chat_id][rid]
        if r["task"]:
            r["task"].cancel()
        del user_reminders[chat_id][rid]
        return True
    return False

# ---------------------------------------------------------------------------
# 4. Telegram Bot Handlers
# ---------------------------------------------------------------------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    name = update.message.from_user.first_name
    await update.message.reply_text(
        f"👋 *សួស្តី {name}! ខ្ញុំជា Reminder Bot របស់អ្នក!*\n\n"
        f"*Hello {name}! I'm your personal Reminder Bot!*\n\n"
        "━━━━━━━━━━━━━━━━\n"
        "🇰🇭 *ភាសាខ្មែរ:*\n"
        "⏰ `រំលឹកខ្ញុំអំពីកិច្ចការ នៅម៉ោង 6ល្ងាច`\n"
        "📅 `រំលឹកខ្ញុំថ្ងៃច័ន្ទ នៅម៉ោង 9ព្រឹក`\n"
        "🧠 `រំលឹកខ្ញុំថ្ងៃស្អែក នៅម៉ោង 8ព្រឹក`\n"
        "⚡ `រំលឹកខ្ញុំក្នុងរយៈពេល 2 ម៉ោង`\n\n"
        "━━━━━━━━━━━━━━━━\n"
        "🇬🇧 *English:*\n"
        "⏰ `remind me about homework at 6pm`\n"
        "📅 `remind me on Monday at 9am`\n"
        "🧠 `remind me tomorrow at 8am`\n"
        "⚡ `remind me in 2 hours`\n\n"
        "━━━━━━━━━━━━━━━━\n"
        "📋 /list — មើលការរំលឹក / See reminders\n"
        "🎓 /school — សាលា / School\n"
        "💼 /work — ការងារ / Work\n"
        "👤 /personal — ផ្ទាល់ខ្លួន / Personal\n\n"
        "📨 *Forward សារ ឬ រូបភាព ណាមួយ!*\n"
        "📨 *Forward any message or photo!*\n\n"
        "ខ្ញុំមិនដែលភ្លេចទេ 😎⚡ I never forget!",
        parse_mode="Markdown"
    )

async def list_reminders(update: Update, context: ContextTypes.DEFAULT_TYPE, filter_cat=None):
    chat_id = update.message.chat_id
    lang = user_lang.get(chat_id, "en")
    all_reminders = user_reminders.get(chat_id, {})
    reminders = {k: v for k, v in all_reminders.items() if filter_cat is None or v.get("category") == filter_cat}

    if not reminders:
        if lang == "kh":
            cat_text = f" *{CATEGORIES_KH.get(filter_cat, filter_cat)}*" if filter_cat else ""
            await update.message.reply_text(
                f"📭 *មិនមានការរំលឹក{cat_text}ទេ!*\n\nកំណត់ការរំលឹកដូចជា:\n`រំលឹកខ្ញុំអំពីថ្នាក់ នៅម៉ោង 8ព្រឹក`",
                parse_mode="Markdown"
            )
        else:
            cat_text = f" *{filter_cat.title()}*" if filter_cat else ""
            await update.message.reply_text(
                f"📭 *No{cat_text} reminders found!*\n\nSet one like:\n`remind me about class at 8am`",
                parse_mode="Markdown"
            )
        return

    keyboard = []
    if lang == "kh":
        cat_text = f" — {CATEGORIES_KH.get(filter_cat, '')}" if filter_cat else ""
        msg = f"📋 *ការរំលឹករបស់អ្នក{cat_text} ({len(reminders)} សរុប):*\n\n"
    else:
        cat_text = f" — {filter_cat.title()}" if filter_cat else ""
        msg = f"📋 *Your Reminders{cat_text} ({len(reminders)} total):*\n\n"

    for rid, r in reminders.items():
        time_str = r["time"].strftime("%A, %b %d at %I:%M %p")
        short_text = r["text"][:25] + "..." if len(r["text"]) > 25 else r["text"]
        cat = r.get("category", "personal")
        emoji = CATEGORIES.get(cat, "📌")
        msg += f"{emoji} *#{rid}* — {short_text}\n⏰ _{time_str}_\n\n"
        if lang == "kh":
            keyboard.append([InlineKeyboardButton(f"🗑 លុប #{rid} — {short_text}", callback_data=f"delete_{rid}")])
        else:
            keyboard.append([InlineKeyboardButton(f"🗑 Delete #{rid} — {short_text}", callback_data=f"delete_{rid}")])

    done_text = "✅ បានហើយ" if lang == "kh" else "✅ Done"
    keyboard.append([InlineKeyboardButton(done_text, callback_data="close")])
    await update.message.reply_text(msg, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(keyboard))

async def list_school(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await list_reminders(update, context, filter_cat="school")

async def list_work(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await list_reminders(update, context, filter_cat="work")

async def list_personal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await list_reminders(update, context, filter_cat="personal")

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    chat_id = query.message.chat_id
    lang = user_lang.get(chat_id, "en")

    if query.data == "close":
        await query.message.delete()
        return

    if query.data.startswith("delete_"):
        rid = int(query.data.split("_")[1])
        success = remove_reminder(chat_id, rid)
        if success:
            if lang == "kh":
                deleted_msgs = [
                    f"🗑 *ការរំលឹក #{rid} បានលុបហើយ!*\nបាត់ទៅក្នុងខ្យល់ 💨",
                    f"✂️ *ការរំលឹក #{rid} ត្រូវបានដកចេញ!*\nអ្នកមានរឿងតិចមួយទៀត 😌",
                    f"💥 *ការរំលឹក #{rid} ត្រូវបានបំផ្លាញ!*\nបាត់ លុប អាឡូ 👋",
                ]
            else:
                deleted_msgs = [
                    f"🗑 *Poof! Reminder #{rid} is gone!*\nVanished into thin air 💨",
                    f"✂️ *Snipped! Reminder #{rid} deleted!*\nOne less thing to worry about 😌",
                    f"💥 *Reminder #{rid} has been destroyed!*\nGone. Deleted. Bye bye 👋",
                ]
            await query.edit_message_text(random.choice(deleted_msgs), parse_mode="Markdown")
        else:
            msg = "⚠️ រកមិនឃើញការរំលឹក!" if lang == "kh" else "⚠️ Couldn't find that reminder!"
            await query.edit_message_text(msg)

    elif query.data.startswith("fwd_settime_"):
        rid = int(query.data.split("_")[2])
        if lang == "kh":
            await query.edit_message_text(
                "⏰ *នៅពេលណាដែលខ្ញុំត្រូវរំលឹកអ្នក?*\n\nប្រាប់ខ្ញុំដូចជា:\n`ថ្ងៃស្អែក នៅម៉ោង 9ព្រឹក`\n`ក្នុងរយៈពេល 2 ម៉ោង`\n`ថ្ងៃច័ន្ទ នៅម៉ោង 6ល្ងាច`",
                parse_mode="Markdown"
            )
        else:
            await query.edit_message_text(
                "⏰ *When should I remind you?*\n\nTell me like:\n`tomorrow at 9am`\n`in 2 hours`\n`Monday at 6pm`",
                parse_mode="Markdown"
            )
        context.user_data["pending_forward_rid"] = rid

async def send_reminder_task(context, chat_id, text, delay, rid, media=None, lang="en"):
    if delay > 0:
        await asyncio.sleep(delay)

    r = user_reminders.get(chat_id, {}).get(rid, {})
    category = r.get("category", "personal")
    lang = r.get("lang", lang)

    await context.bot.send_message(
        chat_id=chat_id,
        text=cool_reminder_fired(text, category, lang),
        parse_mode="Markdown"
    )

    if media:
        media_type = media.get("type")
        file_id = media.get("file_id")
        caption = media.get("caption", "")
        try:
            if media_type == "photo":
                await context.bot.send_photo(chat_id=chat_id, photo=file_id, caption=caption)
            elif media_type == "video":
                await context.bot.send_video(chat_id=chat_id, video=file_id, caption=caption)
            elif media_type == "document":
                await context.bot.send_document(chat_id=chat_id, document=file_id, caption=caption)
            elif media_type == "audio":
                await context.bot.send_audio(chat_id=chat_id, audio=file_id, caption=caption)
            elif media_type == "voice":
                await context.bot.send_voice(chat_id=chat_id, voice=file_id)
            elif media_type == "sticker":
                await context.bot.send_sticker(chat_id=chat_id, sticker=file_id)
        except Exception as e:
            logger.error(f"Error sending media reminder: {e}")

    if chat_id in user_reminders and rid in user_reminders[chat_id]:
        del user_reminders[chat_id][rid]

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        msg = update.message
        if not msg:
            return

        chat_id = msg.chat_id
        text = msg.text or msg.caption or ""
        lang = detect_language(text)
        user_lang[chat_id] = lang

        # Handle forwarded messages
        if msg.forward_date or msg.forward_from or msg.forward_from_chat:
            media = None
            media_text = text or ("សារដែលបានបញ្ជូន" if lang == "kh" else "forwarded message")

            if msg.photo:
                media = {"type": "photo", "file_id": msg.photo[-1].file_id, "caption": msg.caption or ""}
                media_text = msg.caption or ("📷 រូបភាព" if lang == "kh" else "📷 Photo")
            elif msg.video:
                media = {"type": "video", "file_id": msg.video.file_id, "caption": msg.caption or ""}
                media_text = msg.caption or ("🎥 វីដេអូ" if lang == "kh" else "🎥 Video")
            elif msg.document:
                media = {"type": "document", "file_id": msg.document.file_id, "caption": msg.caption or ""}
                media_text = msg.caption or ("📄 ឯកសារ" if lang == "kh" else "📄 Document")
            elif msg.audio:
                media = {"type": "audio", "file_id": msg.audio.file_id, "caption": msg.caption or ""}
                media_text = msg.caption or ("🎵 មាគ៌" if lang == "kh" else "🎵 Audio")
            elif msg.voice:
                media = {"type": "voice", "file_id": msg.voice.file_id}
                media_text = "🎤 សារជាសម្លេង" if lang == "kh" else "🎤 Voice message"
            elif msg.sticker:
                media = {"type": "sticker", "file_id": msg.sticker.file_id}
                media_text = "🎭 Sticker"

            rid = add_reminder(chat_id, media_text, now(), None, "personal", media, lang)
            context.user_data["pending_forward_rid"] = rid
            context.user_data["pending_forward_text"] = media_text
            context.user_data["pending_forward_media"] = media

            btn_text = "⏰ កំណត់ម៉ោងរំលឹក" if lang == "kh" else "⏰ Set reminder time"
            keyboard = [[InlineKeyboardButton(btn_text, callback_data=f"fwd_settime_{rid}")]]

            if lang == "kh":
                await msg.reply_text(
                    f"📨 *បានទទួលសារដែលបញ្ជូនរបស់អ្នក!*\n\n"
                    f"មាតិកា: _{media_text[:50]}_\n\n"
                    f"នៅពេលណាដែលខ្ញុំត្រូវរំលឹកអ្នក?",
                    parse_mode="Markdown",
                    reply_markup=InlineKeyboardMarkup(keyboard)
                )
            else:
                await msg.reply_text(
                    f"📨 *Got your forwarded message!*\n\n"
                    f"Content: _{media_text[:50]}_\n\n"
                    f"When should I remind you about this?",
                    parse_mode="Markdown",
                    reply_markup=InlineKeyboardMarkup(keyboard)
                )
            return

        # Handle pending forward time
        if "pending_forward_rid" in context.user_data:
            remind_at = parse_time_smart(text, lang)
            if remind_at:
                rid = context.user_data.pop("pending_forward_rid")
                fwd_text = context.user_data.pop("pending_forward_text", "your forwarded message")
                fwd_media = context.user_data.pop("pending_forward_media", None)

                if chat_id in user_reminders and rid in user_reminders[chat_id]:
                    delay = (remind_at - now()).total_seconds()
                    if delay <= 0:
                        delay = 1
                    category = detect_category(fwd_text)
                    user_reminders[chat_id][rid]["time"] = remind_at
                    user_reminders[chat_id][rid]["category"] = category
                    user_reminders[chat_id][rid]["media"] = fwd_media
                    user_reminders[chat_id][rid]["lang"] = lang
                    task = asyncio.create_task(send_reminder_task(context, chat_id, fwd_text, delay, rid, fwd_media, lang))
                    user_reminders[chat_id][rid]["task"] = task
                    await msg.reply_text(cool_confirm(remind_at, category, lang), parse_mode="Markdown")
            else:
                if lang == "kh":
                    await msg.reply_text(
                        "🤔 *ខ្ញុំមិនយល់ម៉ោងនោះទេ!*\nសាកល្បង: `ថ្ងៃស្អែក នៅម៉ោង 9ព្រឹក` ឬ `ក្នុងរយៈពេល 2 ម៉ោង`",
                        parse_mode="Markdown"
                    )
                else:
                    await msg.reply_text(
                        "🤔 *Didn't catch that time!*\nTry: `tomorrow at 9am` or `in 2 hours`",
                        parse_mode="Markdown"
                    )
            return

        # Detect reminder intent
        remind_en = re.search(r"remind me", text, re.IGNORECASE)
        remind_kh = re.search(r"រំលឹកខ្ញុំ|ជួយរំលឹក|រំលឹកអំពី", text)

        if remind_en or remind_kh or parse_time_smart(text, lang):
            remind_at = parse_time_smart(text, lang)
            if remind_at:
                category = detect_category(text)
                delay = (remind_at - now()).total_seconds()
                if delay <= 0:
                    delay = 1
                rid = add_reminder(chat_id, text, remind_at, None, category, lang=lang)
                task = asyncio.create_task(send_reminder_task(context, chat_id, text, delay, rid, lang=lang))
                user_reminders[chat_id][rid]["task"] = task
                await msg.reply_text(cool_confirm(remind_at, category, lang), parse_mode="Markdown")
            else:
                if lang == "kh":
                    await msg.reply_text(
                        "🤔 *នៅពេលណាដែលខ្ញុំត្រូវរំលឹកអ្នក?*\n\nសាកល្បង:\n`រំលឹកខ្ញុំអំពីថ្នាក់ ថ្ងៃស្អែក នៅម៉ោង 9ព្រឹក`\n`រំលឹកខ្ញុំក្នុងរយៈពេល 2 ម៉ោង`\n`រំលឹកខ្ញុំថ្ងៃច័ន្ទ នៅម៉ោង 6ល្ងាច`",
                        parse_mode="Markdown"
                    )
                else:
                    await msg.reply_text(
                        "🤔 *When should I remind you?*\n\nTry:\n`remind me about class tomorrow at 9am`\n`remind me in 2 hours`\n`remind me on Monday at 6pm`",
                        parse_mode="Markdown"
                    )
            return

        # Fallback confused response
        if lang == "kh":
            confused = [
                "🤖 *ខ្ញុំមិនយល់ទេ!*\n\nសាកល្បង:\n`រំលឹកខ្ញុំអំពីថ្នាក់ នៅម៉ោង 8ព្រឹក`\n`រំលឹកខ្ញុំថ្ងៃច័ន្ទ នៅម៉ោង 7ល្ងាច`",
                "😅 *អ្វីនោះ?*\n\nខ្ញុំតែយល់ការរំលឹក!\nសាកល្បង:\n`រំលឹកខ្ញុំអំពីកិច្ចការ នៅម៉ោង 6ល្ងាច`",
                "🧐 *ខ្ញុំច្របូកច្របល់!*\n\nដែលដំណើរការ:\n`រំលឹកខ្ញុំអំពីគណិត នៅម៉ោង 9ព្រឹក`",
            ]
        else:
            confused = [
                "🤖 *Beep boop... I don't get that!*\n\nTry:\n`remind me about class at 8am`\n`remind me tomorrow at 9pm`",
                "😅 *Uhh what?*\n\nI only speak reminders!\nTry:\n`remind me about gym at 6pm`",
                "🧐 *I'm confused!*\n\nHere's what works:\n`remind me about math at 9am`\n`remind me on Friday at 8pm`",
            ]
        await msg.reply_text(random.choice(confused), parse_mode="Markdown")
    except Exception as e:
        logger.error(f"Error handling message: {e}")

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Silently catches deployment overlap conflicts without dumping stack trace."""
    if isinstance(context.error, Conflict):
        logger.warning("Deployment conflict detected during polling handover. Resolving automatically...")
    else:
        logger.error("Exception while handling an update:", exc_info=context.error)

# ---------------------------------------------------------------------------
# 5. Entry Point & Execution
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    # Start HTTP server for Render health checks in background thread
    threading.Thread(target=run_server, daemon=True).start()

    # Build Application
    app = ApplicationBuilder().token(TOKEN).build()

    # Register Handlers & Error Guard BEFORE polling starts
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("list", list_reminders))
    app.add_handler(CommandHandler("school", list_school))
    app.add_handler(CommandHandler("work", list_work))
    app.add_handler(CommandHandler("personal", list_personal))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(MessageHandler(filters.ALL, handle_message))
    app.add_error_handler(error_handler)

    print("✅ Bot is running! Go test it on Telegram 🚀")

    # Run polling loop with automatic pending updates cleanup
    app.run_polling(drop_pending_updates=True)