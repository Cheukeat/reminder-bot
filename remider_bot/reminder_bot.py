import re
import asyncio
import calendar
import os
import threading
import pytz
import logging
from datetime import datetime, timedelta
from http.server import HTTPServer, BaseHTTPRequestHandler
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand
from telegram.error import Conflict
from telegram.ext import (
    ApplicationBuilder,
    MessageHandler,
    CommandHandler,
    CallbackQueryHandler,
    filters,
    ContextTypes,
)

# Configure logging
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Environment & Timezone Configuration
TOKEN = os.environ.get("TOKEN")
TZ = pytz.timezone("Asia/Phnom_Penh")

# Khmer Numbers Conversion Mapping
KH_NUMBERS = {'0': '០', '1': '១', '2': '២', '3': '៣', '4': '៤', '5': '៥', '6': '៦', '7': '៧', '8': '៨', '9': '៩'}

def to_khmer_num(number):
    """Converts standard digits to Khmer numerals (e.g., 11 -> ១១)."""
    return "".join(KH_NUMBERS.get(digit, digit) for digit in str(number))

# Month Mappings in English & Khmer
MONTHS_KH = {
    1: "មករា", 2: "កុម្ភៈ", 3: "មីនា", 4: "មេសា", 5: "ឧសភា", 6: "មិថុនា",
    7: "កក្កដា", 8: "សីហា", 9: "កញ្ញា", 10: "តុលា", 11: "វិច្ឆិកា", 12: "ធ្នូ"
}

MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
    "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7,
    "august": 8, "aug": 8, "september": 9, "sep": 9, "october": 10, "oct": 10,
    "november": 11, "nov": 11, "december": 12, "dec": 12,
    "មករា": 1, "កុម្ភៈ": 2, "មីនា": 3, "មេសា": 4, "ឧសភា": 5, "មិថុនា": 6,
    "កក្កដា": 7, "សីហា": 8, "កញ្ញា": 9, "តុលា": 10, "វិច្ឆិកា": 11, "ធ្នូ": 12
}

# Global In-Memory Data Stores
user_reminders = {}
reminder_counter = {}
user_lang = {}
user_pending_date = {}

# --- NEW: To-Do List Data Stores ---
user_todos = {}
todo_counter = {}

# ---------------------------------------------------------------------------
# 1. HTTP Server for Render Health Checks
# ---------------------------------------------------------------------------
class HealthCheckHandler(BaseHTTPRequestHandler):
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
    port = int(os.environ.get("PORT", 8080))
    server = HTTPServer(("0.0.0.0", port), HealthCheckHandler)
    server.serve_forever()

# ---------------------------------------------------------------------------
# 2. Interactive Calendar Generator with Language Switch
# ---------------------------------------------------------------------------
def build_calendar_keyboard(year, month, lang="en"):
    keyboard = []
    lang_btn_label = "🌐 🇰🇭 ប្តូរទៅភាសាខ្មែរ" if lang == "en" else "🌐 🇬🇧 Switch to English"
    next_lang = "kh" if lang == "en" else "en"
    keyboard.append([InlineKeyboardButton(lang_btn_label, callback_data=f"cal_lang_{year}_{month}_{next_lang}")])

    if lang == "kh":
        header_text = f"{MONTHS_KH[month]} {to_khmer_num(year)}"
    else:
        header_text = f"{calendar.month_name[month]} {year}"

    prev_month = 12 if month == 1 else month - 1
    prev_year = year - 1 if month == 1 else year
    next_month = 1 if month == 12 else month + 1
    next_year = year + 1 if month == 12 else year

    keyboard.append([
        InlineKeyboardButton("‹", callback_data=f"cal_nav_{prev_year}_{prev_month}"),
        InlineKeyboardButton(header_text, callback_data="cal_noop"),
        InlineKeyboardButton("›", callback_data=f"cal_nav_{next_year}_{next_month}")
    ])

    if lang == "kh":
        week_days = ["ច", "អ", "ព", "ព្រ", "សុ", "ស", "អា"]
    else:
        week_days = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]

    keyboard.append([InlineKeyboardButton(day, callback_data="cal_noop") for day in week_days])

    month_cal = calendar.monthcalendar(year, month)
    for week in month_cal:
        row = []
        for day in week:
            if day == 0:
                row.append(InlineKeyboardButton(" ", callback_data="cal_noop"))
            else:
                day_label = to_khmer_num(day) if lang == "kh" else str(day)
                row.append(InlineKeyboardButton(day_label, callback_data=f"cal_day_{year}_{month}_{day}"))
        keyboard.append(row)

    cancel_label = "❌ បោះបង់" if lang == "kh" else "❌ Cancel"
    keyboard.append([InlineKeyboardButton(cancel_label, callback_data="cal_cancel")])
    return InlineKeyboardMarkup(keyboard)

# ---------------------------------------------------------------------------
# 3. Helper & Time Parsing Functions
# ---------------------------------------------------------------------------
def now():
    return datetime.now(TZ)

def detect_language(text):
    khmer_chars = re.findall(r'[\u1780-\u17FF]', text)
    return "kh" if len(khmer_chars) > 2 else "en"

def format_time_left(remind_at):
    delta = remind_at - now()
    total_seconds = int(delta.total_seconds())
    if total_seconds <= 0:
        return "due now"
    days = total_seconds // 86400
    hours = (total_seconds % 86400) // 3600
    minutes = (total_seconds % 3600) // 60

    parts = []
    if days > 0:
        parts.append(f"{days}d")
    if hours > 0:
        parts.append(f"{hours}h")
    if minutes > 0 or not parts:
        parts.append(f"{minutes}m")
    return "in " + " ".join(parts)

def parse_time_smart(text, lang="en"):
    text_lower = text.lower().strip()
    match = re.search(r"(?:every|រៀងរាល់)\s*(\d+)\s*(hour|hr|minute|min|ម៉ោង|នាទី)s?", text_lower)
    if match:
        amount = int(match.group(1))
        unit = match.group(2)
        if "hour" in unit or "hr" in unit or "ម៉ោង" in unit:
            return now() + timedelta(hours=amount), timedelta(hours=amount)
        return now() + timedelta(minutes=amount), timedelta(minutes=amount)

    month_regex = r"(january|jan|february|feb|march|mar|april|apr|may|june|jun|july|jul|august|aug|september|sep|october|oct|november|nov|december|dec|មករា|កុម្ភៈ|មីនា|មេសា|ឧសភា|មិថុនា|កក្កដា|សីហា|កញ្ញា|តុលា|វិច្ឆិកា|ធ្នូ)"
    m_str, day, year = None, None, None
    match_md = re.search(fr"{month_regex}\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:\s*,?\s*(\d{{4}}))?", text_lower)
    match_dm = re.search(fr"(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:ខែ\s*)?{month_regex}(?:\s*,?\s*(\d{{4}}))?", text_lower)

    if match_md:
        m_str = match_md.group(1)
        day = int(match_md.group(2))
        year = int(match_md.group(3)) if match_md.group(3) else None
    elif match_dm:
        day = int(match_dm.group(1))
        m_str = match_dm.group(2)
        year = int(match_dm.group(3)) if match_dm.group(3) else None

    if m_str and day:
        month = MONTHS.get(m_str, 1)
        curr_now = now()
        target_year = year if year else curr_now.year
        hour, minute = 9, 0
        time_match = re.search(r"(?:at|នៅម៉ោង)\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm|ព្រឹក|ល្ងាច|យប់)?", text_lower)
        if time_match:
            hour = int(time_match.group(1))
            minute = int(time_match.group(2) or 0)
            period = time_match.group(3)
            if period in ["pm", "ល្ងាច", "យប់"] and hour < 12:
                hour += 12
            elif period in ["am", "ព្រឹក"] and hour == 12:
                hour = 0

        try:
            remind_at = curr_now.replace(year=target_year, month=month, day=day, hour=hour, minute=minute, second=0, microsecond=0)
            if remind_at <= curr_now and not year:
                remind_at = remind_at.replace(year=target_year + 1)
            return remind_at
        except ValueError:
            pass

    match = re.search(r"in (\d+)\s*(hour|hr|minute|min)s?", text_lower)
    if match:
        amount = int(match.group(1))
        unit = match.group(2)
        if "hour" in unit or "hr" in unit:
            return now() + timedelta(hours=amount)
        return now() + timedelta(minutes=amount)

    match = re.search(r"ក្នុងរយៈពេល\s*(\d+)\s*(ម៉ោង|នាទី)", text)
    if match:
        amount = int(match.group(1))
        unit = match.group(2)
        if "ម៉ោង" in unit:
            return now() + timedelta(hours=amount)
        return now() + timedelta(minutes=amount)

    match = re.search(r"ថ្ងៃស្អែក\s*នៅម៉ោង\s*(\d{1,2})(?::(\d{2}))?\s*(ព្រឹក|ល្ងាច|យប់)?", text)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        period = match.group(3)
        if period and period in ["ល្ងាច", "យប់"] and hour < 12:
            hour += 12
        return (now() + timedelta(days=1)).replace(hour=hour, minute=minute, second=0, microsecond=0)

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

    match = re.search(r"(?:at|នៅម៉ោង)\s*(\d{1,2})(?::(\d{2}))?", text_lower)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        remind_at = now().replace(hour=hour, minute=minute, second=0, microsecond=0)
        if remind_at <= now():
            remind_at += timedelta(days=1)
        return remind_at

    return None

def cool_confirm(remind_at, is_recurring=False, lang="en"):
    day_name = remind_at.strftime("%A")
    time_str = remind_at.strftime("%I:%M %p")
    date_str = remind_at.strftime("%B %d, %Y")
    kh_date_str = f"ថ្ងៃទី {to_khmer_num(remind_at.day)} ខែ{MONTHS_KH[remind_at.month]} ឆ្នាំ {to_khmer_num(remind_at.year)}"
    repeat_tag = " (🔄 Repeat Active)" if is_recurring else ""
    if lang == "kh":
        return f"⚡ *បានកំណត់រួចហើយ!*{repeat_tag}\nខ្ញុំនឹងរំលឹកអ្នកនៅ *{kh_date_str}* នៅម៉ោង *{time_str}* 🚀"
    return f"⚡ *LOCKED IN!*{repeat_tag}\nReminder set for *{day_name}, {date_str}* at *{time_str}* 🚀"

def cool_reminder_fired(text, lang="en"):
    if lang == "kh":
        return f"🔔 *អូ! ដល់ម៉ោងហើយ!*\n\nអ្នកបានសុំឱ្យខ្ញុំរំលឹក:\n_{text}_\n\nសូមចុច '✅ យល់ព្រម' ដើម្បីបញ្ជាក់! 💪"
    return f"🔔 *HEY! Wake up!*\n\nYou asked me to remind you:\n_{text}_\n\nPlease tap '✅ OK / Got it' to confirm! 💪"

def add_reminder(chat_id, text, remind_at, task, interval=None, lang="en"):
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
        "interval": interval,
        "lang": lang,
        "acknowledged": False
    }
    return rid

# ---------------------------------------------------------------------------
# 5. Telegram Bot Handlers
# ---------------------------------------------------------------------------
async def setup_bot_commands(application):
    commands = [
        BotCommand("start", "👋 Welcome / ព័ត៌មានដើម"),
        BotCommand("calendar", "📅 Open Calendar / ជ្រើសរើសថ្ងៃខែ"),
        BotCommand("list", "⏰ Reminders / បញ្ជីរំលឹក"),
        BotCommand("todo", "📝 To-Do List / បញ្ជីការងារ"),
        BotCommand("add", "➕ Add To-Do / បន្ថែមការងារ"),
        BotCommand("clearall", "🧹 Clear All Reminders / លុបរំលឹកទាំងអស់"),
        BotCommand("help", "⚡ Guide / របៀបប្រើប្រាស់")
    ]
    await application.bot.set_my_commands(commands)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    name = update.message.from_user.first_name
    await update.message.reply_text(
        f"👋 *សួស្តី {name}! ខ្ញុំជា Reminder & To-Do Bot របស់អ្នក!*\n"
        f"*Hello {name}! Welcome to your personal Assistant Bot!*\n\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "⚡ *QUICK COMMANDS / ពាក្យបញ្ជា*\n"
        "📅 /calendar — Interactive Date Picker (EN/KH)\n"
        "⏰ /list — View active reminders\n"
        "📝 /todo — View your To-Do List\n"
        "➕ `/add <task>` — Add a new To-Do\n"
        "🧹 /clearall — Delete all pending reminders\n"
        "⚡ /help — How to use this bot\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "💡 *PRO TIP:* Tap the *Menu* button in the bottom left corner anytime!",
        parse_mode="Markdown"
    )

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "⚡ *BOT USAGE GUIDE*\n\n"
        "1️⃣ *Interactive Calendar:*\n"
        "• Tap /calendar to pick any year, month, and day.\n\n"
        "2️⃣ *Chat Scheduling (Reminders):*\n"
        "• `remind me tomorrow at 8am`\n"
        "• `រំលឹកខ្ញុំថ្ងៃស្អែក នៅម៉ោង 6ល្ងាច`\n\n"
        "3️⃣ *Repeating Reminders:*\n"
        "• `drink water every 30 minutes`\n\n"
        "4️⃣ *To-Do List:*\n"
        "• Type `/add Buy groceries` to add an item.\n"
        "• Tap /todo to view your list and check items off.",
        parse_mode="Markdown"
    )

# --- TO-DO LIST COMMANDS ---
async def add_todo_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    lang = user_lang.get(chat_id, "en")
    
    text = " ".join(context.args)
    if not text:
        msg = "⚠️ *Please specify a task!*\nExample: `/add Buy coffee`" if lang == "en" else "⚠️ *សូមបញ្ជាក់ការងារ!*\nឧទាហរណ៍: `/add ទិញកាហ្វេ`"
        await update.message.reply_text(msg, parse_mode="Markdown")
        return
        
    if chat_id not in user_todos:
        user_todos[chat_id] = {}
        todo_counter[chat_id] = 0
        
    todo_counter[chat_id] += 1
    tid = todo_counter[chat_id]
    user_todos[chat_id][tid] = text
    
    msg = f"✅ *Added to To-Do:* {text}" if lang == "en" else f"✅ *បានបន្ថែមការងារ:* {text}"
    await update.message.reply_text(msg, parse_mode="Markdown")

async def todo_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    lang = user_lang.get(chat_id, "en")
    todos = user_todos.get(chat_id, {})
    
    if not todos:
        msg = "📭 *Your To-Do list is empty.*\nUse `/add <task>` to add one." if lang == "en" else "📭 *បញ្ជីការងាររបស់អ្នកទទេ។*\nប្រើ `/add <ការងារ>` ដើម្បីបន្ថែម។"
        await update.message.reply_text(msg, parse_mode="Markdown")
        return
        
    await render_todo_list(update.message.reply_text, chat_id, lang)

async def render_todo_list(send_func, chat_id, lang):
    todos = user_todos.get(chat_id, {})
    if not todos:
        msg = "📭 *Your To-Do list is empty.*" if lang == "en" else "📭 *បញ្ជីការងាររបស់អ្នកទទេ។*"
        await send_func(text=msg, parse_mode="Markdown")
        return

    text_lines = ["📝 *Your To-Do List / បញ្ជីការងារ:*\n"]
    keyboard = []
    
    for tid, t_text in todos.items():
        text_lines.append(f"• {t_text}")
        btn_label = f"✅ Done: {t_text[:15]}..." if lang == "en" else f"✅ បញ្ចប់: {t_text[:15]}..."
        keyboard.append([InlineKeyboardButton(btn_label, callback_data=f"deltodo_{tid}")])
        
    clear_lbl = "🧹 Clear All To-Dos / លុបការងារទាំងអស់"
    keyboard.append([InlineKeyboardButton(clear_lbl, callback_data="cleartodo")])
    
    await send_func(text="\n".join(text_lines), reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="Markdown")

# --- REGULAR COMMANDS ---
async def calendar_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    lang = user_lang.get(chat_id, "en")
    curr = now()
    reply_markup = build_calendar_keyboard(curr.year, curr.month, lang=lang)
    prompt = "📅 *ជ្រើសរើសថ្ងៃខែ:*\nចុចលើប៊ូតុងថ្ងៃខែខាងក្រោម:" if lang == "kh" else "📅 *Select Date:*\nTap a date button below:"
    await update.message.reply_text(prompt, reply_markup=reply_markup, parse_mode="Markdown")

async def list_reminders(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    lang = user_lang.get(chat_id, "en")
    reminders = user_reminders.get(chat_id, {})

    if not reminders:
        msg = "📭 *អ្នកមិនទាន់មានការរំលឹកណាមួយទេ!*" if lang == "kh" else "📭 *You have no active reminders right now!*"
        await update.message.reply_text(msg, parse_mode="Markdown")
        return

    text_lines = ["⏰ *Your Active Reminders / បញ្ជីការរំលឹក:*\n"]
    keyboard = []

    sorted_reminders = sorted(reminders.values(), key=lambda x: x["time"])

    for r in sorted_reminders:
        rid = r["id"]
        time_str = r["time"].strftime("%b %d, %Y - %I:%M %p")
        time_left = format_time_left(r["time"])
        repeat_icon = "🔄 " if r.get("interval") else "⏰ "
        
        text_lines.append(f"• *#{rid}* {repeat_icon}`[{time_str}]` *(⏳ {time_left})*\n  └ _{r['text']}_")
        keyboard.append([InlineKeyboardButton(f"🗑️ Delete #{rid}", callback_data=f"del_{rid}")])

    keyboard.append([InlineKeyboardButton("🧹 Clear All / លុបទាំងអស់", callback_data="clear_all_confirm")])
    reply_markup = InlineKeyboardMarkup(keyboard)

    await update.message.reply_text("\n".join(text_lines), reply_markup=reply_markup, parse_mode="Markdown")

async def clear_all_reminders(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    lang = user_lang.get(chat_id, "en")
    if chat_id in user_reminders and user_reminders[chat_id]:
        for r in list(user_reminders[chat_id].values()):
            if r.get("task"):
                r["task"].cancel()
        user_reminders[chat_id].clear()
        msg = "🧹 *ការរំលឹកទាំងអស់ត្រូវបានលុបរួចរាល់!*" if lang == "kh" else "🧹 *All scheduled reminders cleared!*"
    else:
        msg = "📭 *គ្មានការរំលឹកសម្រាប់លុបទេ!*" if lang == "kh" else "📭 *No reminders available to clear!*"
    await update.message.reply_text(msg, parse_mode="Markdown")

async def handle_callback_query(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    chat_id = query.message.chat_id
    data = query.data
    lang = user_lang.get(chat_id, "en")

    # --- TO-DO LIST CALLBACKS ---
    if data.startswith("deltodo_"):
        tid = int(data.split("_")[1])
        if chat_id in user_todos and tid in user_todos[chat_id]:
            completed_task = user_todos[chat_id].pop(tid)
            toast = f"✅ បានបញ្ចប់: {completed_task}" if lang == "kh" else f"✅ Done: {completed_task}"
            await query.answer(toast)
            await render_todo_list(query.edit_message_text, chat_id, lang)
        else:
            await query.answer("⚠️ Task not found!" if lang == "en" else "⚠️ មិនមានការងារនេះទេ!")

    elif data == "cleartodo":
        if chat_id in user_todos:
            user_todos[chat_id].clear()
        msg = "🧹 *លុបបញ្ជីការងារទាំងអស់រួចរាល់!*" if lang == "kh" else "🧹 *All To-Dos cleared!*"
        await query.answer("Cleared!" if lang == "en" else "បានលុប!")
        await query.edit_message_text(msg, parse_mode="Markdown")

    # --- REMINDER CALLBACKS ---
    elif data.startswith("ack_"):
        rid = int(data.split("_")[1])
        if chat_id in user_reminders and rid in user_reminders[chat_id]:
            user_reminders[chat_id][rid]["acknowledged"] = True
            r = user_reminders[chat_id][rid]
            if not r.get("interval"):
                del user_reminders[chat_id][rid]
            ack_text = "✅ *បានទទួល! ខ្ញុំនឹងមិនផ្ញើសាររំលឹកឡើងវិញទេ!*" if lang == "kh" else "✅ *OK! Acknowledged and stopped future alerts!*"
            await query.edit_message_text(text=ack_text, parse_mode="Markdown")
        else:
            ack_text = "✅ *បានទទួលរួចរាល់!*" if lang == "kh" else "✅ *Acknowledged!*"
            await query.edit_message_text(text=ack_text, parse_mode="Markdown")

    elif data.startswith("cal_lang_"):
        _, _, y, m, new_lang = data.split("_")
        user_lang[chat_id] = new_lang
        reply_markup = build_calendar_keyboard(int(y), int(m), lang=new_lang)
        await query.edit_message_reply_markup(reply_markup=reply_markup)

    elif data.startswith("cal_nav_"):
        _, _, y, m = data.split("_")
        reply_markup = build_calendar_keyboard(int(y), int(m), lang=lang)
        await query.edit_message_reply_markup(reply_markup=reply_markup)

    elif data.startswith("cal_day_"):
        _, _, y, m, d = data.split("_")
        year, month, day = int(y), int(m), int(d)
        user_pending_date[chat_id] = {"year": year, "month": month, "day": day}
        if lang == "kh":
            date_kh = f"ថ្ងៃទី {to_khmer_num(day)} ខែ{MONTHS_KH[month]} ឆ្នាំ {to_khmer_num(year)}"
            msg = f"📅 *បានជ្រើសរើសថ្ងៃ:* `{date_kh}`\n\n✏️ *សូមផ្ញើសារបញ្ជាក់កិច្ចការរបស់អ្នក:* (ឧទាហរណ៍: `ថ្ងៃខួបកំណើត` ឬ `ប្រជុំ នៅម៉ោង 2ល្ងាច`):"
        else:
            date_eng = datetime(year, month, day).strftime("%B %d, %Y")
            msg = f"📅 *Selected Date:* `{date_eng}`\n\n✏️ *Reply with your task:* (e.g. `Birthday` or `Meeting at 2pm`):"
        await query.edit_message_text(text=msg, parse_mode="Markdown")

    elif data == "cal_cancel":
        if chat_id in user_pending_date:
            del user_pending_date[chat_id]
        await query.edit_message_text("❌ *បោះបង់ប្រតិទិនរួចរាល់។*" if lang == "kh" else "❌ *Calendar cancelled.*", parse_mode="Markdown")

    elif data == "cal_noop":
        await query.answer()

    elif data.startswith("del_"):
        rid = int(data.split("_")[1])
        if chat_id in user_reminders and rid in user_reminders[chat_id]:
            reminder = user_reminders[chat_id][rid]
            if reminder.get("task"):
                reminder["task"].cancel()
            del user_reminders[chat_id][rid]
            response_text = f"✅ *លុបការរំលឹក #{rid} រួចរាល់!*" if lang == "kh" else f"✅ *Reminder #{rid} deleted!*"
            await query.edit_message_text(text=response_text, parse_mode="Markdown")
        else:
            err_msg = "⚠️ *ការរំលឹកនេះត្រូវ បានលុបរួចហើយ!*" if lang == "kh" else "⚠️ *This reminder was already removed or expired.*"
            await query.message.reply_text(err_msg, parse_mode="Markdown")

    elif data == "clear_all_confirm":
        if chat_id in user_reminders:
            for r in list(user_reminders[chat_id].values()):
                if r.get("task"):
                    r["task"].cancel()
            user_reminders[chat_id].clear()
        text = "🧹 *ការរំលឹកទាំងអស់ត្រូវបានលុបរួចរាល់!*" if lang == "kh" else "🧹 *All scheduled reminders cleared!*"
        await query.edit_message_text(text=text, parse_mode="Markdown")

    elif data.startswith("snooze_"):
        await query.answer()
        parts = data.split("_", 3)
        mins = int(parts[1])
        rid = int(parts[2]) if len(parts) > 3 and parts[2].isdigit() else None
        orig_text = parts[-1]

        if rid and chat_id in user_reminders and rid in user_reminders[chat_id]:
            user_reminders[chat_id][rid]["acknowledged"] = True
            if not user_reminders[chat_id][rid].get("interval"):
                del user_reminders[chat_id][rid]

        snooze_time = now() + timedelta(minutes=mins)
        delay = mins * 60

        new_rid = add_reminder(chat_id, orig_text, snooze_time, None, lang=lang)
        task = asyncio.create_task(send_reminder_task(context, chat_id, orig_text, delay, new_rid, lang=lang))
        user_reminders[chat_id][new_rid]["task"] = task

        confirm_msg = f"⏰ *ពន្យារពេល {mins} នាទីរួចរាល់!*" if lang == "kh" else f"⏰ *Snoozed for {mins} minutes!*"
        await query.message.reply_text(confirm_msg, parse_mode="Markdown")

async def check_ack_retry(context, chat_id, text, rid, interval=None, lang="en"):
    await asyncio.sleep(300)
    if chat_id in user_reminders and rid in user_reminders[chat_id]:
        r = user_reminders[chat_id][rid]
        if not r.get("acknowledged", False):
            ok_btn_text = "✅ OK / យល់ព្រម" if lang == "kh" else "✅ OK / Got it"
            keyboard = [
                [InlineKeyboardButton(ok_btn_text, callback_data=f"ack_{rid}")],
                [
                    InlineKeyboardButton("💤 +5m", callback_data=f"snooze_5_{rid}_{text[:20]}"),
                    InlineKeyboardButton("💤 +15m", callback_data=f"snooze_15_{rid}_{text[:20]}"),
                    InlineKeyboardButton("💤 +1h", callback_data=f"snooze_60_{rid}_{text[:20]}")
                ]
            ]
            retry_prefix = "⚠️ *រំលឹកឡើងវិញ (គ្មានការឆ្លើយតប 5 នាទី!)*\n\n" if lang == "kh" else "⚠️ *REMINDER RETRY (No response for 5 mins!)*\n\n"
            await context.bot.send_message(
                chat_id=chat_id,
                text=retry_prefix + cool_reminder_fired(text, lang),
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode="Markdown"
            )
            asyncio.create_task(check_ack_retry(context, chat_id, text, rid, interval, lang))

async def send_reminder_task(context, chat_id, text, delay, rid, interval=None, lang="en"):
    if delay > 0:
        await asyncio.sleep(delay)

    if chat_id not in user_reminders or rid not in user_reminders[chat_id]:
        return

    r = user_reminders[chat_id][rid]
    lang = r.get("lang", lang)
    r["acknowledged"] = False

    ok_btn_text = "✅ OK / យល់ព្រម" if lang == "kh" else "✅ OK / Got it"
    alarm_kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(ok_btn_text, callback_data=f"ack_{rid}")],
        [
            InlineKeyboardButton("💤 +5m", callback_data=f"snooze_5_{rid}_{text[:20]}"),
            InlineKeyboardButton("💤 +15m", callback_data=f"snooze_15_{rid}_{text[:20]}"),
            InlineKeyboardButton("💤 +1h", callback_data=f"snooze_60_{rid}_{text[:20]}")
        ]
    ])

    await context.bot.send_message(
        chat_id=chat_id,
        text=cool_reminder_fired(text, lang),
        reply_markup=alarm_kb,
        parse_mode="Markdown"
    )

    asyncio.create_task(check_ack_retry(context, chat_id, text, rid, interval, lang))

    if interval:
        next_time = now() + interval
        next_delay = interval.total_seconds()
        task = asyncio.create_task(send_reminder_task(context, chat_id, text, next_delay, rid, interval=interval, lang=lang))
        user_reminders[chat_id][rid]["time"] = next_time
        user_reminders[chat_id][rid]["task"] = task

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        msg = update.message
        if not msg:
            return

        chat_id = msg.chat_id
        text = msg.text or msg.caption or ""
        lang = user_lang.get(chat_id, detect_language(text))
        user_lang[chat_id] = lang

        if chat_id in user_pending_date:
            p = user_pending_date.pop(chat_id)
            year, month, day = p["year"], p["month"], p["day"]
            
            hour, minute = 9, 0
            time_match = re.search(r"(?:at|នៅម៉ោង)\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm|ព្រឹក|ល្ងាច|យប់)?", text.lower())
            if time_match:
                hour = int(time_match.group(1))
                minute = int(time_match.group(2) or 0)
                period = time_match.group(3)
                if period in ["pm", "ល្ងាច", "យប់"] and hour < 12:
                    hour += 12
                elif period in ["am", "ព្រឹក"] and hour == 12:
                    hour = 0

            remind_at = now().replace(year=year, month=month, day=day, hour=hour, minute=minute, second=0, microsecond=0)
            if remind_at <= now() and year == now().year:
                remind_at = remind_at.replace(year=year + 1)

            delay = (remind_at - now()).total_seconds()
            if delay <= 0:
                delay = 1

            rid = add_reminder(chat_id, text, remind_at, None, lang=lang)
            task = asyncio.create_task(send_reminder_task(context, chat_id, text, delay, rid, lang=lang))
            user_reminders[chat_id][rid]["task"] = task
            await msg.reply_text(cool_confirm(remind_at, lang=lang), parse_mode="Markdown")
            return

        parsed = parse_time_smart(text, lang)
        interval = None

        if isinstance(parsed, tuple):
            remind_at, interval = parsed
        else:
            remind_at = parsed

        if remind_at:
            delay = (remind_at - now()).total_seconds()
            if delay <= 0:
                delay = 1

            rid = add_reminder(chat_id, text, remind_at, None, interval=interval, lang=lang)
            task = asyncio.create_task(send_reminder_task(context, chat_id, text, delay, rid, interval=interval, lang=lang))
            user_reminders[chat_id][rid]["task"] = task
            
            await msg.reply_text(cool_confirm(remind_at, is_recurring=bool(interval), lang=lang), parse_mode="Markdown")
        else:
            if lang == "kh":
                await msg.reply_text("🤔 *ខ្ញុំមិនយល់ម៉ោងនោះទេ!* (ប្រើ /calendar ដើម្បីជ្រើសរើសថ្ងៃខែ)", parse_mode="Markdown")
            else:
                await msg.reply_text("🤔 *Didn't catch that time!* Try using /calendar to pick a date.", parse_mode="Markdown")
    except Exception as e:
        logger.error(f"Error handling message: {e}")

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    if isinstance(context.error, Conflict):
        logger.warning("Deployment conflict detected during polling handover.")
    else:
        logger.error("Exception while handling update:", exc_info=context.error)

# ---------------------------------------------------------------------------
# 6. Entry Point & Execution
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    threading.Thread(target=run_server, daemon=True).start()

    app = ApplicationBuilder().token(TOKEN).post_init(setup_bot_commands).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("calendar", calendar_command))
    app.add_handler(CommandHandler("date", calendar_command))
    app.add_handler(CommandHandler("list", list_reminders))
    app.add_handler(CommandHandler("clearall", clear_all_reminders))
    
    # --- TO-DO LIST HANDLERS ---
    app.add_handler(CommandHandler("todo", todo_command))
    app.add_handler(CommandHandler("add", add_todo_command)) # UPDATED: Changed from "addtodo" to "add"
    
    app.add_handler(CallbackQueryHandler(handle_callback_query))
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, handle_message))
    app.add_error_handler(error_handler)

    print("✅ Bot is running! 🚀")
    app.run_polling(drop_pending_updates=True)
