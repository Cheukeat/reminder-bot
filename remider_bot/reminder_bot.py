import re
import asyncio
import random
import os
import threading
import pytz
import logging
import signal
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

# Enable clean logging for Render deployment logs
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

    # Standard time parsing (e.g. "at 6:45pm", "at 6pm", "នៅម៉ោង 6:45ល្ងាច")
    match = re.search(r"(?:at|នៅម៉ោង)?\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm|ព្រឹក|ល្ងាច|យប់)?", text_lower)
    if match and match.group(1):
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        period = match.group(3)
        
        if period and period in ["pm", "ល្ងាច", "យប់"] and hour != 12:
            hour += 12
        elif period and period in ["am", "ព្រឹក"] and hour == 12:
            hour = 0

        remind_at = now().replace(hour=hour, minute=minute, second=0, microsecond=0)
        # If specified time has already passed today, advance to tomorrow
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
        "🇰🇭 *ភាសាខ្មែរ:*\n"
        "⏰ `រំលឹកខ្ញុំអំពីកិច្ចការ នៅម៉ោង 6:45ល្ងាច`\n"
        "📅 `រំលឹកខ្ញុំថ្ងៃស្អែក នៅម៉ោង 8ព្រឹក`\n"
        "⚡ `រំលឹកខ្ញុំក្នុងរយៈពេល 2 ម៉ោង`\n\n"
        "━━━━━━━━━━━━━━━━\n"
        "🇬🇧 *English:*\n"
        "⏰ `remind me about homework at 6:45pm`\n"
        "🧠 `remind me tomorrow at 8am`\n"
        "⚡ `remind me in 2 hours`\n\n"
        "ខ្ញុំមិនដែលភ្លេចទេ 😎⚡ I never forget!",
        parse_mode="Markdown"
    )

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
                await msg.reply_text("🤔 *ខ្ញុំមិនយល់ម៉ោងនោះទេ!* សូមបញ្ជាក់ម៉ោង (ឧទាហរណ៍: `រំលឹកខ្ញុំអំពីកិច្ចការ នៅម៉ោង 6:45ល្ងាច`)", parse_mode="Markdown")
            else:
                await msg.reply_text("🤔 *Didn't catch that time!* Please specify a time (e.g., `remind me about homework at 6:45pm`).", parse_mode="Markdown")
    except Exception as e:
        logger.error(f"Error handling message: {e}")
        await update.message.reply_text("⚠️ An error occurred while processing your reminder. Please try again!")

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Silently handles deployment overlap conflicts without throwing crashes."""
    if isinstance(context.error, Conflict):
        logger.warning("Deployment conflict detected during polling handover. Resolving automatically...")
    else:
        logger.error("Exception while handling an update:", exc_info=context.error)

# ---------------------------------------------------------------------------
# 5. Async Main Application Lifecycle
# ---------------------------------------------------------------------------
async def main():
    # Start HTTP server for Render health checks
    threading.Thread(target=run_server, daemon=True).start()

    # Build Application
    app = ApplicationBuilder().token(TOKEN).build()

    # Register Handlers
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.ALL, handle_message))
    
    # Register Custom Error Handler
    app.add_error_handler(error_handler)

    # Initialize and reset stale session locks
    await app.initialize()
    await app.bot.delete_webhook(drop_pending_updates=True)

    print("✅ Bot is running! Go test it on Telegram 🚀")

    # Start polling
    await app.start()
    await app.updater.start_polling(drop_pending_updates=True)

    # Handle graceful termination on Render SIGTERM signals
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    def stop_signal_handler():
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_signal_handler)
        except NotImplementedError:
            pass

    await stop_event.wait()

    # Clean shutdown steps
    print("🛑 Shutting down bot gracefully...")
    await app.updater.stop()
    await app.stop()
    await app.shutdown()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        print("Bot process stopped.")