import os, json, hmac, hashlib, time, asyncio, logging
from datetime import datetime, timezone
from urllib.parse import parse_qsl
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy import create_engine, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from telegram.ext import Application, CommandHandler, ContextTypes

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("taskflow")
TOKEN = os.environ["TOKEN"]
WEBAPP_URL = os.environ.get("WEBAPP_URL", "https://cheukeat.github.io/reminder-bot/taskflow/telegram.html")
DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./taskflow.db")
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)
engine = create_engine(DATABASE_URL, pool_pre_ping=True, connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {})
Session = sessionmaker(bind=engine, expire_on_commit=False)

class Base(DeclarativeBase): pass
class UserState(Base):
    __tablename__ = "taskflow_user_state"
    telegram_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    state_json: Mapped[str] = mapped_column(Text, default='{"reminders":[],"todos":[]}')
    updated_at: Mapped[str] = mapped_column(String(40), default=lambda: datetime.now(timezone.utc).isoformat())

Base.metadata.create_all(engine)

def verify_init_data(raw: str) -> dict:
    try:
        pairs = dict(parse_qsl(raw, keep_blank_values=True))
        received = pairs.pop("hash")
        auth_date = int(pairs.get("auth_date", "0"))
        if time.time() - auth_date > 86400:
            raise ValueError("Expired Telegram login. Reopen the Mini App.")
        data_check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
        secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
        expected = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, received):
            raise ValueError("Invalid Telegram signature.")
        user = json.loads(pairs["user"])
        return user
    except Exception as exc:
        raise HTTPException(status_code=401, detail=str(exc) or "Invalid Telegram initData")

def load_state(uid):
    with Session() as db:
        row = db.get(UserState, str(uid))
        return json.loads(row.state_json) if row else {"reminders": [], "todos": []}

def save_state(uid, state):
    with Session() as db:
        row = db.get(UserState, str(uid))
        if row is None:
            row = UserState(telegram_id=str(uid))
            db.add(row)
        row.state_json = json.dumps(state, ensure_ascii=False)
        row.updated_at = datetime.now(timezone.utc).isoformat()
        db.commit()

class StatePayload(BaseModel):
    reminders: list = []
    todos: list = []

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [[InlineKeyboardButton("📅 Open TaskFlow", web_app=WebAppInfo(url=WEBAPP_URL))]]
    await update.message.reply_text(
        "👋 Welcome to TaskFlow! Your reminders and To-Do list are synced with your TaskFlow Mini App.",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def due_scheduler(app: Application):
    while True:
        try:
            with Session() as db:
                rows = db.query(UserState).all()
                for row in rows:
                    state = json.loads(row.state_json)
                    changed = False
                    for item in state.get("reminders", []):
                        if item.get("notified") or not item.get("when"):
                            continue
                        try:
                            due = datetime.fromisoformat(item["when"].replace("Z", "+00:00"))
                            if due.tzinfo is None:
                                due = due.replace(tzinfo=timezone.utc)
                            if due.timestamp() <= time.time():
                                user_id = int(row.telegram_id)
                                title = item.get("title", "Reminder")
                                keyboard = [[InlineKeyboardButton("✅ Done", callback_data=f"done:{item.get('id')}")],
                                            [InlineKeyboardButton("💤 +5m", callback_data=f"snooze:5:{item.get('id')}"),
                                             InlineKeyboardButton("💤 +15m", callback_data=f"snooze:15:{item.get('id')}"),
                                             InlineKeyboardButton("💤 +1h", callback_data=f"snooze:60:{item.get('id')}")]]
                                await app.bot.send_message(user_id, f"🔔 Reminder: {title}", reply_markup=InlineKeyboardMarkup(keyboard))
                                repeat = item.get("repeat")
                                if repeat:
                                    if repeat.get("type") == "interval":
                                        due = datetime.fromtimestamp(due.timestamp() + int(repeat.get("ms", 1800000))/1000, timezone.utc)
                                    elif repeat.get("type") == "daily":
                                        from datetime import timedelta
                                        due += timedelta(days=1)
                                    elif repeat.get("type") == "weekly":
                                        from datetime import timedelta
                                        due += timedelta(days=7)
                                    elif repeat.get("type") == "monthly":
                                        from datetime import timedelta
                                        due += timedelta(days=30)
                                    else:
                                        item["notified"] = True
                                    if not item.get("notified"):
                                        item["when"] = due.isoformat()
                                else:
                                    item["notified"] = True
                                changed = True
                        except Exception:
                            log.exception("Could not process due reminder")
                    if changed:
                        row.state_json = json.dumps(state, ensure_ascii=False)
                        row.updated_at = datetime.now(timezone.utc).isoformat()
                db.commit()
        except Exception:
            log.exception("Scheduler cycle failed")
        await asyncio.sleep(20)

async def telegram_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    data = q.data.split(":")
    if len(data) < 2: return
    action = data[0]
    rid = data[-1]
    uid = q.from_user.id
    state = load_state(uid)
    item = next((x for x in state.get("reminders", []) if str(x.get("id")) == rid), None)
    if not item: 
        await q.edit_message_text("This reminder is no longer active.")
        return
    if action == "done":
        state["reminders"].remove(item)
        save_state(uid, state)
        await q.edit_message_text("✅ Reminder completed.")
    elif action == "snooze":
        mins = int(data[1])
        from datetime import timedelta
        item["when"] = (datetime.now(timezone.utc) + timedelta(minutes=mins)).isoformat()
        item["notified"] = False
        save_state(uid, state)
        await q.edit_message_text(f"💤 Snoozed for {mins} minutes.")

@asynccontextmanager
async def lifespan(app: FastAPI):
    bot_app = Application.builder().token(TOKEN).build()
    bot_app.add_handler(CommandHandler("start", start))
    from telegram.ext import CallbackQueryHandler
    bot_app.add_handler(CallbackQueryHandler(telegram_callback))
    await bot_app.initialize()
    await bot_app.start()
    await bot_app.updater.start_polling(drop_pending_updates=True)
    scheduler = asyncio.create_task(due_scheduler(bot_app))
    app.state.bot = bot_app
    yield
    scheduler.cancel()
    await bot_app.updater.stop()
    await bot_app.stop()
    await bot_app.shutdown()

app = FastAPI(title="TaskFlow Sync API", version="1.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET","PUT","OPTIONS"], allow_headers=["*"])

def current_user(init_data: str):
    return verify_init_data(init_data)

@app.get("/health")
def health():
    return {"ok": True, "service": "taskflow-sync"}

@app.get("/api/state")
def get_state(x_telegram_init_data: str = Header(default="")):
    user = current_user(x_telegram_init_data)
    return load_state(user["id"])

@app.put("/api/state")
def put_state(payload: StatePayload, x_telegram_init_data: str = Header(default="")):
    user = current_user(x_telegram_init_data)
    state = {"reminders": payload.reminders, "todos": payload.todos}
    save_state(user["id"], state)
    return {"ok": True, "updatedAt": datetime.now(timezone.utc).isoformat()}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("server:app", host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))
