import re
import asyncio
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

# Configure logging
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Environment & Timezone Configuration
TOKEN = os.environ.get("TOKEN")
TZ = pytz.timezone("Asia/Phnom_Penh")

# Global In-Memory Data Stores
user_reminders = {}
reminder_counter = {}
user_lang = {}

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
# 2. Helper & Parsing Functions
# ---------------------------------------------------------------------------
def now():
    return datetime.now(TZ)

def detect_language(text):
    khmer_chars = re.findall(r'[\u1780-\u17FF]', text)
    return "kh" if len(khmer_chars) > 2 else "en"

def parse_time_smart(text, lang="en"):
    text_lower = text.lower().strip()

    # Recurring detection (e.g. "every 30 mins", "every 2 hours", "រៀងរាល់ 1 ម៉ោង")
    match = re.search(r"(?:every|រៀងរាល់)\s*(\d+)\s*(hour|hr|minute|min|ម៉ោង|នាទី)s?", text_lower)
    if match:
        amount = int(match.group(1))
        unit = match.group(2)
        if "hour" in unit or "hr" in unit or "ម៉ោង" in unit:
            return now() + timedelta(hours=amount), timedelta(hours=amount)
        return now() + timedelta(minutes=amount), timedelta(minutes=amount)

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

    # Generic numbers fallback
    match = re.search(r"(?:at|នៅម៉ោង)\s*(\d{1,2})(?::(\d{2}))?", text_lower)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        remind_at = now().replace(hour=hour, minute=minute, second=0, microsecond=0)
        if remind_at <= now():
            remind_at += timedelta(days=1)
        return remind_at

    return None

# ---------------------------------------------------------------------------
# 3. Message Formatting & Data Helpers
# ---------------------------------------------------------------------------
def cool_confirm(remind_at, is_recurring=False, lang="en"):
    day_name = remind_at.strftime("%A")
    time_str = remind_at.strftime("%I:%M %p")
    date_str = remind_at.strftime("%B %d")
    repeat_tag = " (🔄 Repeat Active)" if is_recurring else ""

    if lang == "kh":
        return f"⚡ *បានកំណត់រួចហើយ!*{repeat_tag}\nខ្ញុំនឹងរំលឹកអ្នកនៅថ្ងៃ *{day_name}, {date_str}* នៅម៉ោង *{time_str}* 🚀"
    return f"⚡ *LOCKED IN!*{repeat_tag}\nReminder set for *{day_name}, {date_str}* at *{time_str}* 🚀"

def cool_reminder_fired(text, lang="en"):
    if lang == "kh":
        return f"🔔 *អូ! ដល់ម៉ោងហើយ!*\n\nអ្នកបានសុំឱ្យខ្ញុំរំលឹក:\n_{text}_\n\nទៅធ្វើវាឥឡូវនេះ! 💪"
    return f"🔔 *HEY! Wake up!*\n\nYou asked me to remind you:\n_{text}_\n\nNow go get it done! 💪"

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
        "lang": lang
    }
    return rid

# ---------------------------------------------------------------------------
# 4. Telegram Bot Handlers
# ---------------------------------------------------------------------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    name = update.message.from_user.first_name
    await update.message.reply_text(
        f"👋 *សួស្តី {name}! ខ្ញុំជា Reminder Bot របស់អ្នក!*\n"
        f"*Hello {name}! I'm your personal Reminder Bot!*\n\n"
        "⚡ *Commands / ពាក្យបញ្ជា:*\n"
        "📋 /list - View active reminders & delete items\n"
        "🧹 /clearall - Clear all active reminders\n\n"
        "⏰ *Examples / ឧទាហរណ៍:*\n"
        "• `remind me about homework at 6pm`\n"
        "• `រំលឹកខ្ញុំអំពីកិច្ចការ នៅម៉ោង ៧ល្ងាច`\n"
        "• `remind me to drink water every 30 minutes` (🔄 Recurring)\n"
        "• `រំលឹកខ្ញុំរៀងរាល់ 1 ម៉ោង`\n\n"
        "I never forget! 😎",
        parse_mode="Markdown"
    )

async def list_reminders(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    lang = user_lang.get(chat_id, "en")
    reminders = user_reminders.get(chat_id, {})

    if not reminders:
        msg = "📭 *អ្នកមិនទាន់មានការរំលឹកណាមួយទេ!*" if lang == "kh" else "📭 *You have no active reminders right now!*"
        await update.message.reply_text(msg, parse_mode="Markdown")
        return

    text_lines = ["📋 *Your Active Reminders / បញ្ជីការរំលឹក:*\n"]
    keyboard = []

    sorted_reminders = sorted(reminders.values(), key=lambda x: x["time"])

    for r in sorted_reminders:
        rid = r["id"]
        time_str = r["time"].strftime("%b %d, %I:%M %p")
        repeat_icon = "🔄 " if r.get("interval") else "⏰ "
        
        text_lines.append(f"• *#{rid}* {repeat_icon}`[{time_str}]`\n  └ _{r['text']}_")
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
    await query.answer()

    chat_id = query.message.chat_id
    data = query.data
    lang = user_lang.get(chat_id, "en")

    # Delete single reminder
    if data.startswith("del_"):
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

    # Clear all reminders
    elif data == "clear_all_confirm":
        if chat_id in user_reminders:
            for r in list(user_reminders[chat_id].values()):
                if r.get("task"):
                    r["task"].cancel()
            user_reminders[chat_id].clear()
        
        text = "🧹 *ការរំលឹកទាំងអស់ត្រូវបានលុបរួចរាល់!*" if lang == "kh" else "🧹 *All scheduled reminders cleared!*"
        await query.edit_message_text(text=text, parse_mode="Markdown")

    # Interactive Snooze Buttons Handler (+5m, +15m, +1h)
    elif data.startswith("snooze_"):
        _, mins, orig_text = data.split("_", 2)
        mins = int(mins)
        snooze_time = now() + timedelta(minutes=mins)
        delay = mins * 60

        rid = add_reminder(chat_id, orig_text, snooze_time, None, lang=lang)
        task = asyncio.create_task(send_reminder_task(context, chat_id, orig_text, delay, rid, lang=lang))
        user_reminders[chat_id][rid]["task"] = task

        confirm_msg = f"⏰ *ពន្យារពេល {mins} នាទីរួចរាល់!*" if lang == "kh" else f"⏰ *Snoozed for {mins} minutes!*"
        await query.message.reply_text(confirm_msg, parse_mode="Markdown")

async def send_reminder_task(context, chat_id, text, delay, rid, interval=None, lang="en"):
    if delay > 0:
        await asyncio.sleep(delay)

    if chat_id not in user_reminders or rid not in user_reminders[chat_id]:
        return

    r = user_reminders[chat_id][rid]
    lang = r.get("lang", lang)

    # Sleek 3-button Snooze Row
    snooze_kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("💤 +5m", callback_data=f"snooze_5_{text[:25]}"),
            InlineKeyboardButton("💤 +15m", callback_data=f"snooze_15_{text[:25]}"),
            InlineKeyboardButton("💤 +1h", callback_data=f"snooze_60_{text[:25]}")
        ]
    ])

    await context.bot.send_message(
        chat_id=chat_id,
        text=cool_reminder_fired(text, lang),
        reply_markup=snooze_kb,
        parse_mode="Markdown"
    )

    # Handle recurring schedules vs standard single reminders
    if interval:
        next_time = now() + interval
        next_delay = interval.total_seconds()
        task = asyncio.create_task(send_reminder_task(context, chat_id, text, next_delay, rid, interval=interval, lang=lang))
        user_reminders[chat_id][rid]["time"] = next_time
        user_reminders[chat_id][rid]["task"] = task
    else:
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
                await msg.reply_text("🤔 *ខ្ញុំមិនយល់ម៉ោងនោះទេ!* (ឧទាហរណ៍: `រំលឹកខ្ញុំ នៅម៉ោង 6ល្ងាច`)", parse_mode="Markdown")
            else:
                await msg.reply_text("🤔 *Didn't catch that time!* Please specify a time (e.g., `remind me about homework at 6pm`).", parse_mode="Markdown")
    except Exception as e:
        logger.error(f"Error handling message: {e}")

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    if isinstance(context.error, Conflict):
        logger.warning("Deployment conflict detected during polling handover.")
    else:
        logger.error("Exception while handling update:", exc_info=context.error)

# ---------------------------------------------------------------------------
# 5. Entry Point & Execution
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    threading.Thread(target=run_server, daemon=True).start()

    app = ApplicationBuilder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("list", list_reminders))
    app.add_handler(CommandHandler("clearall", clear_all_reminders))
    app.add_handler(CallbackQueryHandler(handle_callback_query))
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, handle_message))
    app.add_error_handler(error_handler)

    print("✅ Bot is running! 🚀")
    app.run_polling(drop_pending_updates=True)