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
    ApplicationBuilder, MessageHandler, CommandHandler, 
    CallbackQueryHandler, filters, ContextTypes
)

# Configure logging
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

TOKEN = os.environ.get("TOKEN")
TZ = pytz.timezone("Asia/Phnom_Penh")

DAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}
DAYS_KH = {"ច័ន្ទ": 0, "អង្ារ": 1, "ពុធ": 2, "ព្រហស្បតិ៍": 3, "សុក្រ": 4, "សៅរ": 5, "អាទិត្យ": 6}

CATEGORIES = {"school": "🎓", "work": "💼", "personal": "👤", "health": "", "shopping": "🛒", "other": "📌"}
CATEGORIES_KH = {"school": "🎓 សាលា", "work": "💼 ការងារ", "personal": "👤 ផ្ទាល់ខ្លួន", "health": " សុខភាព", "shopping": "🛒 ទិញឥវ៉ាន់", "other": "📌 ផសេងៗ"}

user_reminders = {}
reminder_counter = {}
user_lang = {}

# ── Health Check Server ──────────────────────────────────────────────────────
class HealthCheckHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"Bot is running!")
    def do_HEAD(self):
        self.send_response(200); self.end_headers()
    def log_message(self, format, *args): pass

def run_server():
    port = int(os.environ.get("PORT", 8080))
    HTTPServer(("0.0.0.0", port), HealthCheckHandler).serve_forever()

# ── Helpers ─────────────────────────────────────────────────────────────────
def now(): return datetime.now(TZ)

def safe(text):
    return text.replace("_", " ").replace("*", " ").replace("`", " ")

def detect_language(text):
    return "kh" if len(re.findall(r'[\u1780-\u17FF]', text)) > 2 else "en"

def get_next_weekday(target_day):
    today = now()
    days_ahead = target_day - today.weekday()
    if days_ahead <= 0: days_ahead += 7
    return today + timedelta(days=days_ahead)

def parse_time_smart(text, lang="en"):
    text_lower = text.lower().strip()
    
    # Relative time
    m = re.search(r"(?:in|ក្នុងរយពេល)\s*(\d+)\s*(hour|hr|minute|min|ម៉ោង|នាទី)", text_lower if lang=="en" else text)
    if m:
        amt = int(m.group(1)); unit = m.group(2)
        if any(u in unit for u in ["hour","hr","ម៉ោង"]): return now() + timedelta(hours=amt)
        return now() + timedelta(minutes=amt)

    # Tomorrow / ថ្ងៃស្ែក
    m = re.search(r"(tomorrow|ថ្ងៃស្អែក)\s+(?:at|នៅម៉ោង)\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm|ព្រឹក|ល្ងាច|យប់)?", text_lower if lang=="en" else text)
    if m:
        h, mi = int(m.group(2)), int(m.group(3) or 0)
        p = m.group(4)
        if p in ["pm","ល្ងាច","យប់"] and h < 12: h += 12
        elif p in ["am","ព្រឹក"] and h == 12: h = 0
        return (now() + timedelta(days=1)).replace(hour=h, minute=mi, second=0, microsecond=0)

    # Weekdays (English & Khmer)
    for name, num in {**DAYS, **DAYS_KH}.items():
        pattern = rf"(?:on\s+|ថ្ងៃ){re.escape(name)}\s+(?:at|នៅម៉ោង)\s*(\d{{1,2}})(?::(\d{{2}}))?\s*(am|pm|ព្រឹក|ល្ងាច|យប់)?"
        m = re.search(pattern, text_lower if lang=="en" else text)
        if m:
            h, mi = int(m.group(1)), int(m.group(2) or 0)
            p = m.group(3)
            if p in ["pm","លងាច","យប់"] and h < 12: h += 12
            elif p in ["am","ព្រឹក"] and h == 12: h = 0
            return get_next_weekday(num).replace(hour=h, minute=mi, second=0, microsecond=0)

    # Today / Tonight / ថ្ងៃនេះ / យប់នេះ
    m = re.search(r"(tonight|today|ថ្ងៃនេះ|យប់នេះ)\s+(?:at|នៅម៉ោង)\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm|ព្រឹក|ល្ងាច|យប់)?", text_lower if lang=="en" else text)
    if m:
        h, mi = int(m.group(2)), int(m.group(3) or 0)
        p = m.group(4)
        if p in ["pm","ល្ងាច","យប់"] and h < 12: h += 12
        elif p in ["am","ព្រឹក"] and h == 12: h = 0
        remind_at = now().replace(hour=h, minute=mi, second=0, microsecond=0)
        if remind_at <= now(): remind_at += timedelta(days=1)
        return remind_at

    # Generic time fallback
    m = re.search(r"(?:at|នៅម៉ោង)?\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm|ព្ឹក|ល្ងាច|យប់)", text_lower if lang=="en" else text)
    if m:
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        p = m.group(3)
        if p in ["pm","ល្ងាច","យប់"] and h < 12: h += 12
        elif p in ["am","ព្រឹក"] and h == 12: h = 0
        remind_at = now().replace(hour=h, minute=mi, second=0, microsecond=0)
        if remind_at <= now(): remind_at += timedelta(days=1)
        return remind_at
        
    return None

def detect_category(text):
    t = text.lower()
    if any(w in t for w in ["class","homework","school","study","exam","assignment","teacher","សាលា","មេរៀន","កិច្ចការ","បរឡង","គ្រូ"]): return "school"
    if any(w in t for w in ["work","meeting","boss","office","deadline","project","ការងារ","កិចចប្រជុំ","អតិថិជន"]): return "work"
    if any(w in t for w in ["doctor","medicine","health","gym","workout","ពេទ្យ","ថ្នាំ","សុខភាព","ហាត់ប្រាណ"]): return "health"
    if any(w in t for w in ["buy","shop","store","grocery","ទិញ","ផ្សារ","ហាង"]): return "shopping"
    return "personal"

# ── Responses ────────────────────────────────────────────────────────────────
def cool_confirm(remind_at, category, lang="en"):
    emoji = CATEGORIES.get(category, "📌")
    day_name = remind_at.strftime("%A"); time_str = remind_at.strftime("%I:%M %p"); date_str = remind_at.strftime("%B %d")
    if lang == "kh":
        cat_kh = CATEGORIES_KH.get(category, "📌 ផ្សេងៗ")
        return f"⚡ បានកំណត់រួចហើយ! {emoji}\nខ្ញុំនឹងរំលឹកអ្នកនៅថ្ងៃ {day_name}, {date_str} នៅម៉ោង {time_str}\nប្រភេទ: {cat_kh} 🐘"
    return f" LOCKED IN! {emoji}\nReminder set for {day_name}, {date_str} at {time_str}\nCategory: {category.title()} 🐘"

def cool_reminder_fired(text, category="personal", lang="en"):
    emoji = CATEGORIES.get(category, "📌"); safe_text = safe(text)
    if lang == "kh":
        return f"🔔 អូ! ដល់ម៉ោងហើយ! {emoji}\n\nអ្នកបានសុំឱ្យខ្ញុំរំលឹក:\n{safe_text}\n\nទៅធ្វើវាឥូវនេះ! 💪"
    return f"🔔 HEY! Wake up! {emoji}\n\nYou asked me to remind you:\n{safe_text}\n\nNow go get it done! 💪"

# ── Storage ──────────────────────────────────────────────────────────────────
def add_reminder(chat_id, text, remind_at, task, category="personal", media=None, lang="en"):
    if chat_id not in user_reminders:
        user_reminders[chat_id] = {}; reminder_counter[chat_id] = 0
    reminder_counter[chat_id] += 1
    rid = reminder_counter[chat_id]
    user_reminders[chat_id][rid] = {"id": rid, "text": text, "time": remind_at, "task": task, "category": category, "media": media, "lang": lang}
    return rid

def remove_reminder(chat_id, rid):
    if chat_id in user_reminders and rid in user_reminders[chat_id]:
        r = user_reminders[chat_id][rid]
        if r["task"]: r["task"].cancel()
        del user_reminders[chat_id][rid]; return True
    return False

# ── Handlers ─────────────────────────────────────────────────────────────────
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    name = update.message.from_user.first_name
    await update.message.reply_text(
        f"👋 សួស្ី {name}! ខ្ញុំជា Reminder Bot របស់អ្នក!\nHello {name}! I am your personal Reminder Bot!\n\n"
        "━━━━━━━━━━━━━━━━\n🇰🇭 ភាសាខ្មែរ:\n⏰ រំលឹកខ្ញុំអំពីកិច្ចការ នៅម៉ោង 6ល្ងាច\n"
        "📅 រំលឹកខ្ញុំថ្ងៃច័ន្ទ នៅម៉ោង 9ព្រឹក\n រំលឹកខ្ញុំថ្ងៃស្អែក នៅម៉ោង 8ព្ឹក\n"
        " រំលឹកខ្ុំក្នុងរយៈពេល 2 ម៉ោង\n\n━━━━━━━━━━━━━━━━\n🇬🇧 English:\n"
        "⏰ remind me about homework at 6pm\n📅 remind me on Monday at 9am\n"
        "🧠 remind me tomorrow at 8am\n⚡ remind me in 2 hours\n\n"
        "━━━━━━━━━━━━━━━━\n/list - មើលការរំលឹក / See all reminders\n"
        "/school - សាលា / School reminders\n/work - ការងារ / Work reminders\n"
        "/personal - ផ្ទាល់ខលួន / Personal reminders\n\n"
        "📨 Forward សារ ឬ រូបភាព ណាមួយ!\n📨 Forward any message or photo!\n\n"
        "ខ្ញុំមិនដែលភ្លេចទេ! I never forget! 😎⚡"
    )

async def list_reminders(update: Update, context: ContextTypes.DEFAULT_TYPE, filter_cat=None):
    chat_id = update.message.chat_id; lang = user_lang.get(chat_id, "en")
    all_r = user_reminders.get(chat_id, {})
    reminders = {k:v for k,v in all_r.items() if filter_cat is None or v.get("category")==filter_cat}
    if not reminders:
        msg = " មិនមានការរំលឹកទេ!" if lang=="kh" else "📭 No reminders found!"
        await update.message.reply_text(msg); return
    
    keyboard = []; msg = f"📋 {'ការរំលឹករបស់អ្នក' if lang=='kh' else 'Your Reminders'} ({len(reminders)}):\n\n"
    for rid, r in reminders.items():
        ts = r["time"].strftime("%A, %b %d at %I:%M %p"); st = r["text"][:25]+"..." if len(r["text"])>25 else r["text"]
        emoji = CATEGORIES.get(r.get("category","personal"), "📌")
        msg += f"{emoji} #{rid} - {st}\n⏰ {ts}\n\n"
        btn_txt = f"🗑 លុប #{rid}" if lang=="kh" else f"🗑 Delete #{rid}"
        keyboard.append([InlineKeyboardButton(btn_txt, callback_data=f"delete_{rid}")])
    
    keyboard.append([InlineKeyboardButton("✅ បានហើយ" if lang=="kh" else "✅ Done", callback_data="close")])
    await update.message.reply_text(msg, reply_markup=InlineKeyboardMarkup(keyboard))

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query; await query.answer(); chat_id = query.message.chat_id; lang = user_lang.get(chat_id, "en")
    if query.data == "close": await query.message.delete(); return
    if query.data.startswith("delete_"):
        rid = int(query.data.split("_")[1]); success = remove_reminder(chat_id, rid)
        if success:
            msgs = [f"🗑 ការរំលឹក #{rid} បានលុបហើយ! 💨", f"✂️ ការរំលឹក #{rid} ត្រូវបានដកចេញ! 😌"] if lang=="kh" \
                   else [f"🗑 Poof! Reminder #{rid} is gone! 💨", f"✂️ Snipped! Reminder #{rid} deleted! 😌"]
            await query.edit_message_text(random.choice(msgs))
        else:
            await query.edit_message_text("️ រកមិនឃើញការរំលឹក!" if lang=="kh" else "⚠️ Reminder not found!")
    elif query.data.startswith("fwd_settime_"):
        rid = int(query.data.split("_")[2]); context.user_data["pending_forward_rid"] = rid
        txt = "⏰ នៅពេលណាដែលខ្ញុំត្រូវរំលឹកអ្ក?\nប្រាប់ខ្ញុំដូចជា: ថ្ងៃស្អែក នៅម៉ោង 9ព្រឹក" if lang=="kh" \
              else "⏰ When should I remind you?\nTell me like: tomorrow at 9am"
        await query.edit_message_text(txt)

async def send_reminder_task(context, chat_id, text, delay, rid, media=None, lang="en"):
    try:
        if delay > 0: await asyncio.sleep(delay)
        r = user_reminders.get(chat_id, {}).get(rid, {}); category = r.get("category", "personal"); lang = r.get("lang", lang)
        await context.bot.send_message(chat_id=chat_id, text=cool_reminder_fired(text, category, lang))
        if media:
            mt, fid, cap = media.get("type"), media.get("file_id"), media.get("caption", "")
            try:
                if mt=="photo": await context.bot.send_photo(chat_id, fid, caption=cap)
                elif mt=="video": await context.bot.send_video(chat_id, fid, caption=cap)
                elif mt=="document": await context.bot.send_document(chat_id, fid, caption=cap)
                elif mt=="audio": await context.bot.send_audio(chat_id, fid, caption=cap)
                elif mt=="voice": await context.bot.send_voice(chat_id, fid)
                elif mt=="sticker": await context.bot.send_sticker(chat_id, fid)
            except Exception as e: logger.error(f"Media error: {e}")
        if chat_id in user_reminders and rid in user_reminders[chat_id]: del user_reminders[chat_id][rid]
    except Exception as e: logger.error(f"Task error: {e}")

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        msg = update.message
        if not msg: return
        chat_id = msg.chat_id; text = msg.text or msg.caption or ""; lang = detect_language(text); user_lang[chat_id] = lang

        # Forwarded messages
        if msg.forward_date or msg.forward_from or msg.forward_from_chat:
            media = None; media_text = text or ("សារដែលបានបញ្ជូន" if lang=="kh" else "forwarded message")
            if msg.photo: media={"type":"photo","file_id":msg.photo[-1].file_id,"caption":msg.caption or ""}; media_text=msg.caption or ("📷 រូបភាព" if lang=="kh" else "📷 Photo")
            elif msg.video: media={"type":"video","file_id":msg.video.file_id,"caption":msg.caption or ""}; media_text=msg.caption or ("🎥 វីដេអូ" if lang=="kh" else "🎥 Video")
            elif msg.document: media={"type":"document","file_id":msg.document.file_id,"caption":msg.caption or ""}; media_text=msg.caption or ("📄 ឯកសារ" if lang=="kh" else "📄 Document")
            
            rid = add_reminder(chat_id, media_text, now(), None, "personal", media, lang)
            context.user_data.update({"pending_forward_rid": rid, "pending_forward_text": media_text, "pending_forward_media": media})
            btn = "⏰ កំណត់ម៉ោងរំលឹក" if lang=="kh" else "⏰ Set reminder time"
            await msg.reply_text(f"📨 {'បានទទួលសារ!' if lang=='kh' else 'Got forwarded message!'}\n{safe(media_text[:50])}\n\n{'នៅពេលណា?' if lang=='kh' else 'When should I remind you?'}", 
                                 reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(btn, callback_data=f"fwd_settime_{rid}")]]))
            return

        # Pending forward time setup
        if "pending_forward_rid" in context.user_data:
            remind_at = parse_time_smart(text, lang)
            if remind_at:
                rid = context.user_data.pop("pending_forward_rid"); fwd_text = context.user_data.pop("pending_forward_text"); fwd_media = context.user_data.pop("pending_forward_media")
                if chat_id in user_reminders and rid in user_reminders[chat_id]:
                    delay = max((remind_at - now()).total_seconds(), 1); category = detect_category(fwd_text)
                    user_reminders[chat_id][rid].update({"time": remind_at, "category": category, "media": fwd_media, "lang": lang})
                    task = asyncio.create_task(send_reminder_task(context, chat_id, fwd_text, delay, rid, fwd_media, lang))
                    user_reminders[chat_id][rid]["task"] = task
                    await msg.reply_text(cool_confirm(remind_at, category, lang))
            else:
                await msg.reply_text("🤔 ខ្ញុំមិនយល់ម៉ោងនោះទេ!" if lang=="kh" else "🤔 Didn't catch that time!")
            return

        # Regular reminder intent
        if re.search(r"remind me|រំលឹកខ្ុំ|ជួយរំលឹក|រំលឹកអំពី", text, re.IGNORECASE):
            remind_at = parse_time_smart(text, lang)
            if remind_at:
                category = detect_category(text); delay = max((remind_at - now()).total_seconds(), 1)
                rid = add_reminder(chat_id, text, remind_at, None, category, lang=lang)
                task = asyncio.create_task(send_reminder_task(context, chat_id, text, delay, rid, lang=lang))
                user_reminders[chat_id][rid]["task"] = task
                await msg.reply_text(cool_confirm(remind_at, category, lang))
            else:
                hint = "🤔 នៅពេលណាដែលខ្ញុំត្រូវរំលឹកអ្ក?\nសាកល្បង: រំលឹកខ្ញុំអំពីថ្នាក់ ថ្ៃស្អែក នៅម៉ោង 9ព្រឹក" if lang=="kh" \
                       else " When should I remind you?\nTry: remind me about class tomorrow at 9am"
                await msg.reply_text(hint)
            return

        # Confused response for non-reminder messages
        confused = ["🤖 ខ្ញុំមិនយល់ទេ! សាកល្បង: រំលឹកខ្ញុំអំពីថ្នាក់ នៅម៉ោង 8ព្រឹក" if lang=="kh" else "🤖 Beep boop... Try: remind me about class at 8am"]
        await msg.reply_text(random.choice(confused))

    except Exception as e:
        logger.error(f"Error handling message: {e}")
        try: await update.message.reply_text("⚠️ មានបញហាកើតឡើង! សូមព្យាយាមម្តងទៀត!" if user_lang.get(msg.chat_id,"en")=="kh" else "️ An error occurred. Please try again!")
        except: pass

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    if isinstance(context.error, Conflict): logger.warning("Deployment conflict detected. Resolving automatically...")
    else: logger.error("Exception while handling an update:", exc_info=context.error)

# ── Entry Point ──────────────────────────────────────────────────────────────
if __name__ == "__main__":
    threading.Thread(target=run_server, daemon=True).start()
    app = ApplicationBuilder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("list", list_reminders))
    app.add_handler(CommandHandler("school", lambda u,c: list_reminders(u,c,filter_cat="school")))
    app.add_handler(CommandHandler("work", lambda u,c: list_reminders(u,c,filter_cat="work")))
    app.add_handler(CommandHandler("personal", lambda u,c: list_reminders(u,c,filter_cat="personal")))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(MessageHandler(filters.ALL, handle_message))
    app.add_error_handler(error_handler)
    print("✅ Bot is running! Go test it on Telegram ")
    app.run_polling(drop_pending_updates=True)