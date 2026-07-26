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
# 1. HTTP Server for Render Health Checks (Safe for Web Services & Workers)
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

def parse_time_smart(text, lang="en"):
    """Parses English and Khmer time strings into a future datetime object."""
    text_lower = text.lower().strip()

    # English relative time: "in X hours/minutes"
    match = re.search(r"in (\d+)\s*(hour|hr|minute|min)s?", text_lower)
    if match:
        amount = int(match.group(1))
        unit = match.group(2)
        if "hour" in unit or "hr" in unit:
            return now() + timedelta(hours=amount)
        return now() + timedelta(minutes=amount)

    # Khmer relative time: "ក្នុងរយៈពេល X ម៉ោង/នាទី"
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

    # English date time: "tomorrow at X"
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

    # Standard English time parsing: "at 6pm", "6:45pm", "6pm"
    match = re.search(r"(?:at)?\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)", text_lower)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        period = match.group(3)
        if period == "pm" and hour != 12:
            hour += 12
        elif period and period == "am" and hour == 12:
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
        return f"⚡ *បានកំណត់រួចហើយ!* {emoji}\nខ្ញុំនឹងរំលឹកអ្នកនៅថ្ងៃ *{day_name}, {date_str}* នៅម៉ោង *{time_str}*\nប្រភេទ: *{cat_kh}* 🐘"
    return f"⚡ *LOCKED IN!* {emoji}\nReminder set for *{day_name}, {date_str}* at *{time_str}*\nCategory: *{category.title()}* 🐘"

def cool_reminder_fired(text, category="personal", lang="en"):
    emoji = CATEGORIES.get(category, "📌")
    if lang == "kh":
        return f"🔔 *អូ! ដល់ម៉ោងហើយ!* {emoji}\n\nអ្នកបានសុំឱ្យខ្ញុំរំលឹក:\n_{text}_\n\nទៅធ្វើវាឥឡូវនេះ! 💪"
    return f"🔔 *HEY! Wake up!* {emoji}\n\nYou asked me to remind you:\n_{text}_\n\nNow go get it done! 💪"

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

# ---------------------------------------------------------------------------
# 4. Telegram Bot Handlers & Custom Error Guard
# ---------------------------------------------------------------------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    name = update.message.from_user.first_name
    await update.message.reply_text(
        f"👋 *សួស្តី {name}! ខ្ញុំជា Reminder Bot របស់អ្នក!*\n\n"
        f"*Hello {name}! I'm your personal Reminder Bot!*\n\n"
        "━━━━━━━━━━━━━━━━\n"
        "🇰🇭 *ពាក្យបញ្ជា / Commands:*\n"
        "📋 /list - មើលបញ្ជីរំលឹក និងលុប (View & delete reminders)\n"
        "🧹 /clearall - លុបបញ្ជីទាំងអស់ (Delete all reminders)\n\n"
        "━━━━━━━━━━━━━━━━\n"
        "⏰ *ឧទាហរណ៍ / Examples:*\n"
        "• `remind me about homework at 6pm`\n"
        "• `រំលឹកខ្ញុំអំពីកិច្ចការ នៅម៉ោង 6ល្ងាច`\n"
        "• `remind me in 10 minutes`\n\n"
        "ខ្ញុំមិនដែលភ្លេចទេ 😎⚡ I never forget!",
        parse_mode="Markdown"
    )

async def list_reminders(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Displays active reminders with quick interactive delete buttons."""
    chat_id = update.effective_chat.id
    lang = user_lang.get(chat_id, "en")
    reminders = user_reminders.get(chat_id, {})

    if not reminders:
        msg = "📭 *អ្នកមិនទាន់មានការរំលឹកណាមួយទេ!*" if lang == "kh" else "📭 *You have no active reminders right now!*"
        await update.message.reply_text(msg, parse_mode="Markdown")
        return

    text_lines = ["📋 *បញ្ជីការរំលឹករបស់អ្នក / Your Active Reminders:*\n"]
    keyboard = []

    # Sort reminders by scheduled time
    sorted_reminders = sorted(reminders.values(), key=lambda x: x["time"])

    for r in sorted_reminders:
        rid = r["id"]
        cat_emoji = CATEGORIES.get(r["category"], "📌")
        time_str = r["time"].strftime("%b %d, %I:%M %p")
        
        text_lines.append(f"• *#{rid}* {cat_emoji} `[{time_str}]`\n  └ _{r['text']}_")
        keyboard.append([InlineKeyboardButton(f"🗑️ Delete #{rid}", callback_data=f"del_{rid}")])

    keyboard.append([InlineKeyboardButton("🧹 Clear All / លុបទាំងអស់", callback_data="clear_all_confirm")])
    reply_markup = InlineKeyboardMarkup(keyboard)

    await update.message.reply_text("\n".join(text_lines), reply_markup=reply_markup, parse_mode="Markdown")

async def clear_all_reminders(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Direct command to purge all user reminders."""
    chat_id = update.effective_chat.id
    lang = user_lang.get(chat_id, "en")
    
    if chat_id in user_reminders and user_reminders[chat_id]:
        for r in list(user_reminders[chat_id].values()):
            if r.get("task"):
                r["task"].cancel()
        user_reminders[chat_id].clear()
        msg = "🧹 *ការរំលឹកទាំងអស់ត្រូវបានលុបរួចរាល់!*" if lang == "kh" else "🧹 *All scheduled reminders have been cleared!*"
    else:
        msg = "📭 *គ្មានការរំលឹកសម្រាប់លុបទេ!*" if lang == "kh" else "📭 *No reminders available to clear!*"
        
    await update.message.reply_text(msg, parse_mode="Markdown")

async def handle_callback_query(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles button clicks for deletion and snoozing."""
    query = update.callback_query
    await query.answer()

    chat_id = query.message.chat_id
    data = query.data
    lang = user_lang.get(chat_id, "en")

    # Delete specific reminder
    if data.startswith("del_"):
        rid = int(data.split("_")[1])
        if chat_id in user_reminders and rid in user_reminders[chat_id]:
            reminder = user_reminders[chat_id][rid]
            if reminder.get("task"):
                reminder["task"].cancel()
            del user_reminders[chat_id][rid]

            response_text = f"✅ *លុបការរំលឹក #{rid} រួចរាល់!*" if lang == "kh" else f"✅ *Reminder #{rid} deleted successfully!*"
            await query.edit_message_text(text=response_text, parse_mode="Markdown")
        else:
            err_msg = "⚠️ *ការរំលឹកនេះត្រូវ បានលុបរួចហើយ!*" if lang == "kh" else "⚠️ *This reminder was already removed or expired.*"
            await query.message.reply_text(err_msg, parse_mode="Markdown")

    # Clear all confirmation callback
    elif data == "clear_all_confirm":
        if chat_id in user_reminders:
            for r in list(user_reminders[chat_id].values()):
                if r.get("task"):
                    r["task"].cancel()
            user_reminders[chat_id].clear()
        
        text = "🧹 *ការរំលឹកទាំងអស់ត្រូវបានលុបរួចរាល់!*" if lang == "kh" else "🧹 *All scheduled reminders cleared successfully!*"
        await query.edit_message_text(text=text, parse_mode="Markdown")

    # Snooze callback (snooze for 10 minutes)
    elif data.startswith("snooze_"):
        orig_text = data.split("snooze_")[1]
        snooze_time = now() + timedelta(minutes=10)
        delay = 600

        rid = add_reminder(chat_id, orig_text, snooze_time, None, category="personal", lang=lang)
        task = asyncio.create_task(send_reminder_task(context, chat_id, orig_text, delay, rid, lang=lang))
        user_reminders[chat_id][rid]["task"] = task

        confirm_msg = "⏰ *ពន្យារពេល 10 នាទីរួចរាល់!*" if lang == "kh" else "⏰ *Snoozed for 10 minutes!*"
        await query.message.reply_text(confirm_msg, parse_mode="Markdown")

async def send_reminder_task(context, chat_id, text, delay, rid, media=None, lang="en"):
    if delay > 0:
        await asyncio.sleep(delay)

    # Verify task hasn't been cancelled/deleted while waiting
    if chat_id not in user_reminders or rid not in user_reminders[chat_id]:
        return

    r = user_reminders[chat_id][rid]
    category = r.get("category", "personal")
    lang = r.get("lang", lang)

    # Cool interactive Snooze button attached when the reminder fires!
    keyboard = [[InlineKeyboardButton("⏰ Snooze 10m", callback_data=f"snooze_{text[:30]}")]]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await context.bot.send_message(
        chat_id=chat_id,
        text=cool_reminder_fired(text, category, lang),
        reply_markup=reply_markup,
        parse_mode="Markdown"
    )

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
                await msg.reply_text("🤔 *ខ្ញុំមិនយល់ម៉ោងនោះទេ!* សូមបញ្ជាក់ម៉ោង (ឧទាហរណ៍: `រំលឹកខ្ញុំអំពីកិច្ចការ នៅម៉ោង 6ល្ងាច`)", parse_mode="Markdown")
            else:
                await msg.reply_text("🤔 *Didn't catch that time!* Please specify a time (e.g., `remind me about homework at 6pm`).", parse_mode="Markdown")
    except Exception as e:
        logger.error(f"Error handling message: {e}")
        try:
            await update.message.reply_text("⚠️ An error occurred while processing your reminder. Please try again!")
        except Exception:
            pass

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

    # Register Handlers
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("list", list_reminders))
    app.add_handler(CommandHandler("clearall", clear_all_reminders))
    app.add_handler(CallbackQueryHandler(handle_callback_query))
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, handle_message))
    app.add_error_handler(error_handler)

    print("✅ Bot is running! Go test it on Telegram 🚀")

    # Run polling loop with automatic pending updates cleanup
    app.run_polling(drop_pending_updates=True)