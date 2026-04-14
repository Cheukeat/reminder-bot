import re
import asyncio
import random
import os
import threading
from datetime import datetime, timedelta
import pytz
TZ = pytz.timezone("Asia/Phnom_Penh")
from http.server import HTTPServer, BaseHTTPRequestHandler
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ApplicationBuilder, MessageHandler, CommandHandler, CallbackQueryHandler, filters, ContextTypes

TOKEN = os.environ.get("TOKEN")

DAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2,
    "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6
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

def get_next_weekday(target_day):
    today = datetime.now(TZ)
    days_ahead = target_day - today.weekday()
    if days_ahead <= 0:
        days_ahead += 7
    return today + timedelta(days=days_ahead)

def parse_time(text):
    match = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", text, re.IGNORECASE)
    if not match:
        return None, None
    hour = int(match.group(1))
    minute = int(match.group(2) or 0)
    period = match.group(3)
    if period and period.lower() == "pm" and hour != 12:
        hour += 12
    elif period and period.lower() == "am" and hour == 12:
        hour = 0
    return hour, minute

def cool_confirm(remind_at):
    day_name = remind_at.strftime("%A")
    time_str = remind_at.strftime("%I:%M %p")
    date_str = remind_at.strftime("%B %d")
    responses = [
        f"⚡ *LOCKED IN!*\nYour reminder is set for *{day_name}, {date_str}* at *{time_str}*\nI'm like an elephant — I _never_ forget 🐘",
        f"🎯 *BOOM! Done!*\nI'll hit you up on *{day_name}* at *{time_str}* sharp!\nGo relax, I got you 😎",
        f"🚀 *We're all set!*\nReminder locked for *{day_name}, {date_str}* at *{time_str}*\nYou can count on me! 💪",
        f"🔐 *Reminder secured!*\n_{day_name}, {date_str} at {time_str}_\nI'll slide into your chat right on time 😏",
        f"✨ *Consider it done, boss!*\nPinging you on *{day_name}* at *{time_str}*\nNow go crush your day! 🔥",
        f"🧠 *Stored in my memory banks!*\n*{day_name}, {date_str}* — *{time_str}*\nI don't sleep, so neither does your reminder 👾",
    ]
    return random.choice(responses)

def cool_reminder_fired(text):
    responses = [
        f"🔔 *HEY! Wake up!*\n\nYou asked me to remind you about:\n_{text}_\n\nNow go get it done! 💪",
        f"⏰ *DING DING DING!*\n\nReminder alert:\n_{text}_\n\nYou got this! 🚀",
        f"👋 *Psst... hey you!*\n\nDon't forget:\n_{text}_\n\nI did my job, now do yours 😄",
        f"🚨 *REMINDER INCOMING!*\n\n_{text}_\n\nYou set this for a reason — go do it! 🔥",
        f"💥 *BOOM! Reminder time!*\n\n_{text}_\n\nLet's gooo! ⚡",
    ]
    return random.choice(responses)

def add_reminder(chat_id, text, remind_at, task):
    if chat_id not in user_reminders:
        user_reminders[chat_id] = {}
        reminder_counter[chat_id] = 0
    reminder_counter[chat_id] += 1
    rid = reminder_counter[chat_id]
    user_reminders[chat_id][rid] = {
        "id": rid,
        "text": text,
        "time": remind_at,
        "task": task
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
        "Here's what I can do for you:\n\n"
        "⏰ *Remind by time:*\n"
        "`remind me about homework at 6pm`\n\n"
        "📅 *Remind by day:*\n"
        "`remind me on Monday at 11pm`\n"
        "`remind me on Friday at 9:30am`\n\n"
        "📋 *See all reminders:*\n"
        "/list\n\n"
        "📨 *Forward any message* and I'll ask when!\n\n"
        "I don't sleep and I _never_ forget 😎⚡",
        parse_mode="Markdown"
    )

async def list_reminders(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.message.chat_id
    reminders = user_reminders.get(chat_id, {})

    if not reminders:
        await update.message.reply_text(
            "📭 *No reminders found!*\n\n"
            "You're all clear... for now 😏\n\n"
            "Set one like:\n`remind me about class at 8am`",
            parse_mode="Markdown"
        )
        return

    keyboard = []
    msg = f"📋 *Your Reminders ({len(reminders)} total):*\n\n"

    for rid, r in reminders.items():
        time_str = r["time"].strftime("%A, %b %d at %I:%M %p")
        short_text = r["text"][:30] + "..." if len(r["text"]) > 30 else r["text"]
        msg += f"*#{rid}* — {short_text}\n⏰ _{time_str}_\n\n"
        keyboard.append([InlineKeyboardButton(f"🗑 Delete #{rid} — {short_text}", callback_data=f"delete_{rid}")])

    keyboard.append([InlineKeyboardButton("✅ Done", callback_data="close")])
    await update.message.reply_text(msg, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(keyboard))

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
            await query.edit_message_text("⚠️ Couldn't find that reminder — maybe it already fired!")

async def send_reminder_task(context, chat_id, text, delay, rid):
    await asyncio.sleep(delay)
    await context.bot.send_message(
        chat_id=chat_id,
        text=cool_reminder_fired(text),
        parse_mode="Markdown"
    )
    if chat_id in user_reminders and rid in user_reminders[chat_id]:
        del user_reminders[chat_id][rid]

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    chat_id = msg.chat_id
    text = msg.text or ""

    day_match = re.search(
        r"remind me.{0,20}(monday|tuesday|wednesday|thursday|friday|saturday|sunday).{0,20}at (\d{1,2})(?::(\d{2}))?\s*(am|pm)?",
        text, re.IGNORECASE
    )
    time_match = re.search(
        r"remind me.{0,30}at (\d{1,2})(?::(\d{2}))?\s*(am|pm)?",
        text, re.IGNORECASE
    )

    if day_match:
        day_name = day_match.group(1).lower()
        hour = int(day_match.group(2))
        minute = int(day_match.group(3) or 0)
        period = day_match.group(4)
        if period and period.lower() == "pm" and hour != 12:
            hour += 12
        elif period and period.lower() == "am" and hour == 12:
            hour = 0
        remind_at = get_next_weekday(DAYS[day_name]).replace(hour=hour, minute=minute, second=0, microsecond=0)
        delay = (remind_at - datetime.now(TZ)).total_seconds()
        rid = add_reminder(chat_id, text, remind_at, None)
        task = asyncio.create_task(send_reminder_task(context, chat_id, text, delay, rid))
        user_reminders[chat_id][rid]["task"] = task
        await msg.reply_text(cool_confirm(remind_at), parse_mode="Markdown")

    elif time_match:
        hour = int(time_match.group(1))
        minute = int(time_match.group(2) or 0)
        period = time_match.group(3)
        if period and period.lower() == "pm" and hour != 12:
            hour += 12
        elif period and period.lower() == "am" and hour == 12:
            hour = 0
        now = datetime.now(TZ)
        remind_at = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if remind_at < now:
            remind_at += timedelta(days=1)
        delay = (remind_at - now).total_seconds()
        rid = add_reminder(chat_id, text, remind_at, None)
        task = asyncio.create_task(send_reminder_task(context, chat_id, text, delay, rid))
        user_reminders[chat_id][rid]["task"] = task
        await msg.reply_text(cool_confirm(remind_at), parse_mode="Markdown")

    elif msg.forward_date:
        await msg.reply_text(
            "📨 *Ooh a forwarded message!*\nWhen should I remind you about this?\n\n"
            "Say something like:\n`Monday at 9pm` or `at 3:30pm` 😊",
            parse_mode="Markdown"
        )
        context.user_data["pending_forward"] = msg.text or "your forwarded message"

    elif "pending_forward" in context.user_data:
        hour, minute = parse_time(text)
        if hour is not None:
            now = datetime.now(TZ)
            remind_at = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if remind_at < now:
                remind_at += timedelta(days=1)
            delay = (remind_at - now).total_seconds()
            fwd = context.user_data.pop("pending_forward")
            rid = add_reminder(chat_id, fwd, remind_at, None)
            task = asyncio.create_task(send_reminder_task(context, chat_id, fwd, delay, rid))
            user_reminders[chat_id][rid]["task"] = task
            await msg.reply_text(cool_confirm(remind_at), parse_mode="Markdown")
        else:
            await msg.reply_text(
                "🤔 *Hmm I didn't catch that time!*\nTry something like `3pm` or `14:30` 😅",
                parse_mode="Markdown"
            )

    else:
        confused = [
            "🤖 *Beep boop... I don't get that!*\n\nTry:\n`remind me about class at 8am`\n`remind me on Wednesday at 7pm`",
            "😅 *Uhh what?*\n\nI only speak reminders!\nTry:\n`remind me about gym at 6pm`",
            "🧐 *I'm confused!*\n\nHere's what works:\n`remind me about math at 9am`\n`remind me on Friday at 8pm`",
        ]
        await msg.reply_text(random.choice(confused), parse_mode="Markdown")

if __name__ == "__main__":
    threading.Thread(target=run_server, daemon=True).start()
    app = ApplicationBuilder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("list", list_reminders))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(MessageHandler(filters.ALL, handle_message))
    print("✅ Bot is running! Go test it on Telegram 🚀")
    app.run_polling()