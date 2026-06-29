import re
import asyncio
import random
import os
import threading
import pytz
from datetime import datetime, timedelta
from http.server import HTTPServer, BaseHTTPRequestHandler
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ApplicationBuilder, MessageHandler, CommandHandler, CallbackQueryHandler, filters, ContextTypes

TOKEN = os.environ.get("TOKEN")
TZ = pytz.timezone("Asia/Phnom_Penh")

DAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2,
    "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6
}

CATEGORIES = {
    "school": "🎓", "work": "💼", "personal": "👤",
    "health": "💊", "shopping": "🛒", "other": "📌"
}

user_reminders = {}
reminder_counter = {}

class Handler(BaseHTTPRequestHandler):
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
    HTTPServer(("0.0.0.0", 8080), Handler).serve_forever()

def now():
    return datetime.now(TZ)

def get_next_weekday(target_day):
    today = now()
    days_ahead = target_day - today.weekday()
    if days_ahead <= 0:
        days_ahead += 7
    return today + timedelta(days=days_ahead)

def parse_time_smart(text):
    text = text.lower().strip()

    # "in X hours/minutes"
    match = re.search(r"in (\d+)\s*(hour|hr|minute|min)s?", text)
    if match:
        amount = int(match.group(1))
        unit = match.group(2)
        if "hour" in unit or "hr" in unit:
            return now() + timedelta(hours=amount), None
        else:
            return now() + timedelta(minutes=amount), None

    # "tomorrow at X"
    match = re.search(r"tomorrow\s+at\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", text)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        period = match.group(3)
        if period and period == "pm" and hour != 12:
            hour += 12
        elif period and period == "am" and hour == 12:
            hour = 0
        remind_at = (now() + timedelta(days=1)).replace(hour=hour, minute=minute, second=0, microsecond=0)
        return remind_at, None

    # "tonight/today at X"
    match = re.search(r"(?:tonight|today)\s+at\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", text)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        period = match.group(3)
        if period and period == "pm" and hour != 12:
            hour += 12
        elif period and period == "am" and hour == 12:
            hour = 0
        remind_at = now().replace(hour=hour, minute=minute, second=0, microsecond=0)
        if remind_at < now():
            remind_at += timedelta(days=1)
        return remind_at, None

    # "on Monday at X"
    day_match = re.search(
        r"(?:on\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\s+at\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?",
        text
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
        remind_at = get_next_weekday(DAYS[day_name]).replace(hour=hour, minute=minute, second=0, microsecond=0)
        return remind_at, None

    # "at X pm/am" or just time
    match = re.search(r"at\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", text)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        period = match.group(3)
        if period and period == "pm" and hour != 12:
            hour += 12
        elif period and period == "am" and hour == 12:
            hour = 0
        remind_at = now().replace(hour=hour, minute=minute, second=0, microsecond=0)
        if remind_at < now():
            remind_at += timedelta(days=1)
        return remind_at, None

    # just a time like "3pm" or "14:30"
    match = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)", text)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        period = match.group(3)
        if period and period == "pm" and hour != 12:
            hour += 12
        elif period and period == "am" and hour == 12:
            hour = 0
        remind_at = now().replace(hour=hour, minute=minute, second=0, microsecond=0)
        if remind_at < now():
            remind_at += timedelta(days=1)
        return remind_at, None

    return None, None

def detect_category(text):
    text = text.lower()
    if any(w in text for w in ["class", "homework", "school", "study", "exam", "assignment", "teacher"]):
        return "school"
    if any(w in text for w in ["work", "meeting", "boss", "office", "deadline", "project", "client"]):
        return "work"
    if any(w in text for w in ["doctor", "medicine", "health", "gym", "workout", "exercise"]):
        return "health"
    if any(w in text for w in ["buy", "shop", "store", "grocery", "market"]):
        return "shopping"
    return "personal"

def cool_confirm(remind_at, category):
    emoji = CATEGORIES.get(category, "📌")
    day_name = remind_at.strftime("%A")
    time_str = remind_at.strftime("%I:%M %p")
    date_str = remind_at.strftime("%B %d")
    responses = [
        f"⚡ *LOCKED IN!* {emoji}\nReminder set for *{day_name}, {date_str}* at *{time_str}*\nCategory: *{category.title()}*\nI never forget 🐘",
        f"🎯 *BOOM! Done!* {emoji}\nI'll hit you up on *{day_name}* at *{time_str}* sharp!\nCategory: *{category.title()}* — Go relax 😎",
        f"🚀 *We're all set!* {emoji}\nReminder locked for *{day_name}, {date_str}* at *{time_str}*\nCategory: *{category.title()}* 💪",
        f"✨ *Consider it done, boss!* {emoji}\nPinging you on *{day_name}* at *{time_str}*\nCategory: *{category.title()}* 🔥",
    ]
    return random.choice(responses)

def cool_reminder_fired(text, category="personal"):
    emoji = CATEGORIES.get(category, "📌")
    responses = [
        f"🔔 *HEY! Wake up!* {emoji}\n\nYou asked me to remind you:\n_{text}_\n\nNow go get it done! 💪",
        f"⏰ *DING DING DING!* {emoji}\n\nReminder:\n_{text}_\n\nYou got this! 🚀",
        f"👋 *Psst... hey you!* {emoji}\n\nDon't forget:\n_{text}_\n\nI did my job, now do yours 😄",
        f"🚨 *REMINDER TIME!* {emoji}\n\n_{text}_\n\nYou set this for a reason — go do it! 🔥",
    ]
    return random.choice(responses)

def add_reminder(chat_id, text, remind_at, task, category="personal", media=None):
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
        "media": media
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

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    name = update.message.from_user.first_name
    await update.message.reply_text(
        f"👋 *Yo {name}! I'm your personal Reminder Bot!*\n\n"
        "Here's what I can do:\n\n"
        "⏰ *By time:*\n`remind me about homework at 6pm`\n\n"
        "📅 *By day:*\n`remind me on Monday at 11pm`\n\n"
        "🧠 *Smart:*\n`remind me tomorrow at 9am`\n`remind me in 2 hours`\n`remind me tonight at 8pm`\n\n"
        "🏷 *Auto categories:* school 🎓 work 💼 health 💊\n\n"
        "📋 *See reminders:* /list\n"
        "🎓 *School only:* /school\n"
        "💼 *Work only:* /work\n"
        "👤 *Personal only:* /personal\n\n"
        "📨 *Forward any message or photo* and I'll remind you!\n\n"
        "I don't sleep and I _never_ forget 😎⚡",
        parse_mode="Markdown"
    )

async def list_reminders(update: Update, context: ContextTypes.DEFAULT_TYPE, filter_cat=None):
    chat_id = update.message.chat_id
    all_reminders = user_reminders.get(chat_id, {})
    reminders = {k: v for k, v in all_reminders.items() if filter_cat is None or v.get("category") == filter_cat}

    if not reminders:
        cat_text = f" *{filter_cat.title()}*" if filter_cat else ""
        await update.message.reply_text(
            f"📭 *No{cat_text} reminders found!*\n\nSet one like:\n`remind me about class at 8am`",
            parse_mode="Markdown"
        )
        return

    keyboard = []
    cat_text = f" — {filter_cat.title()}" if filter_cat else ""
    msg = f"📋 *Your Reminders{cat_text} ({len(reminders)} total):*\n\n"

    for rid, r in reminders.items():
        time_str = r["time"].strftime("%A, %b %d at %I:%M %p")
        short_text = r["text"][:25] + "..." if len(r["text"]) > 25 else r["text"]
        cat = r.get("category", "personal")
        emoji = CATEGORIES.get(cat, "📌")
        msg += f"{emoji} *#{rid}* — {short_text}\n⏰ _{time_str}_\n\n"
        keyboard.append([InlineKeyboardButton(f"🗑 Delete #{rid} — {short_text}", callback_data=f"delete_{rid}")])

    keyboard.append([InlineKeyboardButton("✅ Done", callback_data="close")])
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

    if query.data == "close":
        await query.message.delete()
        return

    if query.data.startswith("delete_"):
        rid = int(query.data.split("_")[1])
        success = remove_reminder(chat_id, rid)
        if success:
            deleted_msgs = [
                f"🗑 *Poof! Reminder #{rid} is gone!*\nVanished into thin air 💨",
                f"✂️ *Snipped! Reminder #{rid} deleted!*\nOne less thing to worry about 😌",
                f"💥 *Reminder #{rid} has been destroyed!*\nGone. Deleted. Bye bye 👋",
            ]
            await query.edit_message_text(random.choice(deleted_msgs), parse_mode="Markdown")
        else:
            await query.edit_message_text("⚠️ Couldn't find that reminder!")

    elif query.data.startswith("cat_"):
        parts = query.data.split("_")
        cat = parts[1]
        rid = int(parts[2])
        if chat_id in user_reminders and rid in user_reminders[chat_id]:
            user_reminders[chat_id][rid]["category"] = cat
            remind_at = user_reminders[chat_id][rid]["time"]
            await query.edit_message_text(cool_confirm(remind_at, cat), parse_mode="Markdown")

    elif query.data.startswith("fwd_"):
        parts = query.data.split("_", 2)
        action = parts[1]
        rid = int(parts[2])
        if action == "settime":
            await query.edit_message_text(
                "⏰ *When should I remind you?*\n\nTell me like:\n`tomorrow at 9am`\n`in 2 hours`\n`Monday at 6pm`",
                parse_mode="Markdown"
            )
            context.user_data["pending_forward_rid"] = rid

async def send_reminder_task(context, chat_id, text, delay, rid, media=None):
    await asyncio.sleep(delay)
    r = user_reminders.get(chat_id, {}).get(rid, {})
    category = r.get("category", "personal")

    await context.bot.send_message(
        chat_id=chat_id,
        text=cool_reminder_fired(text, category),
        parse_mode="Markdown"
    )

    # Resend the forwarded media if any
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
        except Exception:
            pass

    if chat_id in user_reminders and rid in user_reminders[chat_id]:
        del user_reminders[chat_id][rid]

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    chat_id = msg.chat_id
    text = msg.text or msg.caption or ""

    # Handle forwarded messages with media
    if getattr(msg, "forward_origin", None) or getattr(msg, "forward_date", None):
        media = None
        media_text = text or "forwarded message"

        if msg.photo:
            media = {"type": "photo", "file_id": msg.photo[-1].file_id, "caption": msg.caption or ""}
            media_text = msg.caption or "📷 Photo"
        elif msg.video:
            media = {"type": "video", "file_id": msg.video.file_id, "caption": msg.caption or ""}
            media_text = msg.caption or "🎥 Video"
        elif msg.document:
            media = {"type": "document", "file_id": msg.document.file_id, "caption": msg.caption or ""}
            media_text = msg.caption or "📄 Document"
        elif msg.audio:
            media = {"type": "audio", "file_id": msg.audio.file_id, "caption": msg.caption or ""}
            media_text = msg.caption or "🎵 Audio"
        elif msg.voice:
            media = {"type": "voice", "file_id": msg.voice.file_id}
            media_text = "🎤 Voice message"
        elif msg.sticker:
            media = {"type": "sticker", "file_id": msg.sticker.file_id}
            media_text = "🎭 Sticker"

        rid = add_reminder(chat_id, media_text, now(), None, "personal", media)
        context.user_data["pending_forward_rid"] = rid
        context.user_data["pending_forward_text"] = media_text
        context.user_data["pending_forward_media"] = media

        keyboard = [[InlineKeyboardButton("⏰ Set reminder time", callback_data=f"fwd_settime_{rid}")]]
        await msg.reply_text(
            f"📨 *Got your forwarded message!*\n\n"
            f"Content: _{media_text[:50]}_\n\n"
            f"When should I remind you about this?",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return

    # Handle pending forward time input
    if "pending_forward_rid" in context.user_data:
        remind_at, _ = parse_time_smart(text)
        if remind_at:
            rid = context.user_data.pop("pending_forward_rid")
            fwd_text = context.user_data.pop("pending_forward_text", "your forwarded message")
            fwd_media = context.user_data.pop("pending_forward_media", None)

            if chat_id in user_reminders and rid in user_reminders[chat_id]:
                delay = (remind_at - now()).total_seconds()
                category = detect_category(fwd_text)
                user_reminders[chat_id][rid]["time"] = remind_at
                user_reminders[chat_id][rid]["category"] = category
                user_reminders[chat_id][rid]["media"] = fwd_media
                task = asyncio.create_task(send_reminder_task(context, chat_id, fwd_text, delay, rid, fwd_media))
                user_reminders[chat_id][rid]["task"] = task
                await msg.reply_text(cool_confirm(remind_at, category), parse_mode="Markdown")
        else:
            await msg.reply_text(
                "🤔 *Didn't catch that time!*\nTry: `tomorrow at 9am` or `in 2 hours` or `Monday at 6pm`",
                parse_mode="Markdown"
            )
        return

    # Detect reminder intent
    remind_match = re.search(r"remind me", text, re.IGNORECASE)
    if remind_match:
        remind_at, _ = parse_time_smart(text)
        if remind_at:
            category = detect_category(text)
            delay = (remind_at - now()).total_seconds()
            rid = add_reminder(chat_id, text, remind_at, None, category)
            task = asyncio.create_task(send_reminder_task(context, chat_id, text, delay, rid))
            user_reminders[chat_id][rid]["task"] = task
            await msg.reply_text(cool_confirm(remind_at, category), parse_mode="Markdown")
        else:
            await msg.reply_text(
                "🤔 *When should I remind you?*\n\nTry:\n`remind me about class tomorrow at 9am`\n`remind me in 2 hours`\n`remind me on Monday at 6pm`",
                parse_mode="Markdown"
            )
        return

    confused = [
        "🤖 *Beep boop... I don't get that!*\n\nTry:\n`remind me about class at 8am`\n`remind me tomorrow at 9pm`\n`remind me in 30 minutes`",
        "😅 *Uhh what?*\n\nI only speak reminders!\nTry:\n`remind me about gym at 6pm`",
        "🧐 *I'm confused!*\n\nHere's what works:\n`remind me about math at 9am`\n`remind me on Friday at 8pm`",
    ]
    await msg.reply_text(random.choice(confused), parse_mode="Markdown")

if __name__ == "__main__":
    threading.Thread(target=run_server, daemon=True).start()
    app = ApplicationBuilder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("list", list_reminders))
    app.add_handler(CommandHandler("school", list_school))
    app.add_handler(CommandHandler("work", list_work))
    app.add_handler(CommandHandler("personal", list_personal))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(MessageHandler(filters.ALL, handle_message))
    print("✅ Bot is running! Go test it on Telegram 🚀")
    app.run_polling()
