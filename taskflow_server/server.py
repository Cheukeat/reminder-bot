import os, json, hmac, hashlib, secrets, time, asyncio, logging
from datetime import datetime, timezone, timedelta
from urllib.parse import parse_qsl
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Depends
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, String, Text, Integer, inspect, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes
import logging

logging.getLogger("httpx").setLevel(logging.WARNING)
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
    state_json: Mapped[str] = mapped_column(Text, default='{"reminders":[],"todos":[],"tombstones":[]}')
    revision: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[str] = mapped_column(String(40), default=lambda: datetime.now(timezone.utc).isoformat())

class PairCode(Base):
    __tablename__ = "taskflow_pair_codes"
    code_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    telegram_id: Mapped[str] = mapped_column(String(32), index=True)
    expires_at: Mapped[float]
    used: Mapped[int] = mapped_column(Integer, default=0)

class DeviceToken(Base):
    __tablename__ = "taskflow_device_tokens"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    telegram_id: Mapped[str] = mapped_column(String(32), index=True)
    created_at: Mapped[str] = mapped_column(String(40), default=lambda: datetime.now(timezone.utc).isoformat())

Base.metadata.create_all(engine)
# create_all does not add columns to an existing database; migrate the first version safely.
if "revision" not in {c["name"] for c in inspect(engine).get_columns("taskflow_user_state")}:
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE taskflow_user_state ADD COLUMN revision INTEGER NOT NULL DEFAULT 0"))

def utcnow(): return datetime.now(timezone.utc)
def hash_secret(value: str) -> str: return hashlib.sha256(value.encode()).hexdigest()
def default_state(): return {"reminders": [], "todos": [], "tombstones": []}

def verify_init_data(raw: str) -> dict:
    try:
        pairs = dict(parse_qsl(raw, keep_blank_values=True))
        received = pairs.pop("hash")
        auth_date = int(pairs.get("auth_date", "0"))
        if abs(time.time() - auth_date) > 86400:
            raise ValueError("Telegram login expired. Reopen the Mini App.")
        data_check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
        secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
        expected = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, received):
            raise ValueError("Invalid Telegram signature.")
        return json.loads(pairs["user"])
    except Exception as exc:
        raise HTTPException(status_code=401, detail=str(exc) or "Invalid Telegram initData")

def load_state(uid):
    with Session() as db:
        row = db.get(UserState, str(uid))
        if not row: return {"state": default_state(), "revision": 0, "updatedAt": None}
        data = json.loads(row.state_json)
        for key in ("reminders", "todos", "tombstones"): data.setdefault(key, [])
        return {"state": data, "revision": row.revision, "updatedAt": row.updated_at}

def merge_state(old, incoming):
    # Each record carries updatedAt. Deletions are retained as tombstones so they
    # propagate to devices that were offline when the deletion happened.
    result = default_state()
    tombs = {}
    for tomb in (old.get("tombstones", []) + incoming.get("tombstones", [])):
        key = (tomb.get("kind"), str(tomb.get("recordId", tomb.get("id"))))
        if key[0] and key[1] != "None":
            if key not in tombs or str(tomb.get("deletedAt", "")) > str(tombs[key].get("deletedAt", "")):
                tombs[key] = {**tomb, "id": f"{key[0]}:{key[1]}", "kind": key[0], "recordId": key[1]}
    result["tombstones"] = list(tombs.values())
    for kind in ("reminders", "todos"):
        records = {}
        for item in old.get(kind, []) + incoming.get(kind, []):
            rid = str(item.get("id", ""))
            if not rid: continue
            if rid not in records or str(item.get("updatedAt", "")) > str(records[rid].get("updatedAt", "")):
                records[rid] = item
        for rid, item in records.items():
            tomb = tombs.get((kind, rid))
            if tomb and str(tomb.get("deletedAt", "")) >= str(item.get("updatedAt", "")):
                continue
            result[kind].append(item)
    return result

def save_state(uid, incoming):
    with Session() as db:
        row = db.get(UserState, str(uid))
        old = json.loads(row.state_json) if row else default_state()
        merged = merge_state(old, incoming)
        if row is None:
            row = UserState(telegram_id=str(uid))
            db.add(row)
        row.state_json = json.dumps(merged, ensure_ascii=False)
        row.revision = (row.revision or 0) + 1
        row.updated_at = utcnow().isoformat()
        db.commit()
        return {"state": merged, "revision": row.revision, "updatedAt": row.updated_at}

async def issue_pair_code(uid):
    code = f"{secrets.randbelow(1000000):06d}"
    with Session() as db:
        # Invalidate prior unused codes for this account.
        for row in db.query(PairCode).filter_by(telegram_id=str(uid), used=0).all():
            row.used = 1
        db.add(PairCode(code_hash=hash_secret(code), telegram_id=str(uid), expires_at=time.time()+600, used=0))
        db.commit()
    return code

async def start(update, context):
    keyboard = [[InlineKeyboardButton("📅 Open TaskFlow", web_app=WebAppInfo(url=WEBAPP_URL))]]
    await update.message.reply_text("👋 Welcome to TaskFlow. Open your Mini App to manage synced reminders and tasks.\n\nTo connect your website/PWA, send /link and enter the one-time code there.", reply_markup=InlineKeyboardMarkup(keyboard))

async def link_command(update, context):
    code = await issue_pair_code(update.effective_user.id)
    await update.message.reply_text(f"🔐 Your TaskFlow linking code is: {code}\n\nEnter this code in TaskFlow → Settings → Connect Telegram.\nIt expires in 10 minutes and can only be used once. Do not share it.")

async def due_scheduler(app):
    while True:
        try:
            with Session() as db:
                rows = db.query(UserState).all()
                for row in rows:
                    state = json.loads(row.state_json)
                    changed = False
                    for item in state.get("reminders", []):
                        if item.get("notified") or not item.get("when"): continue
                        try:
                            due = datetime.fromisoformat(item["when"].replace("Z", "+00:00"))
                            if due.tzinfo is None: due = due.replace(tzinfo=timezone.utc)
                            if due.timestamp() > time.time(): continue
                            uid = int(row.telegram_id)
                            rid = str(item.get("id", ""))
                            title = item.get("title", "Reminder")
                            keyboard = [[InlineKeyboardButton("✅ Done", callback_data=f"done:{rid}")],
                                [InlineKeyboardButton("💤 +5m", callback_data=f"snooze:5:{rid}"), InlineKeyboardButton("💤 +15m", callback_data=f"snooze:15:{rid}"), InlineKeyboardButton("💤 +1h", callback_data=f"snooze:60:{rid}")]]
                            await app.bot.send_message(uid, f"🔔 Reminder: {title}", reply_markup=InlineKeyboardMarkup(keyboard))
                            repeat = item.get("repeat")
                            if repeat:
                                if repeat.get("type") == "interval":
                                    due += timedelta(milliseconds=int(repeat.get("ms", 1800000)))
                                elif repeat.get("type") == "daily": due += timedelta(days=1)
                                elif repeat.get("type") == "weekly": due += timedelta(days=7)
                                elif repeat.get("type") == "monthly":
                                    # Calendar-month progression, clamped to last day.
                                    import calendar
                                    month = due.month % 12 + 1
                                    year = due.year + (1 if due.month == 12 else 0)
                                    due = due.replace(year=year, month=month, day=min(due.day, calendar.monthrange(year, month)[1]))
                                else:
                                    item["notified"] = True
                                if not item.get("notified"):
                                    item["when"] = due.isoformat()
                                    item["updatedAt"] = utcnow().isoformat()
                            else:
                                item["notified"] = True
                                item["updatedAt"] = utcnow().isoformat()
                            changed = True
                        except Exception:
                            log.exception("Could not process reminder %s", item.get("id"))
                    if changed:
                        row.state_json = json.dumps(state, ensure_ascii=False)
                        row.revision += 1
                        row.updated_at = utcnow().isoformat()
                db.commit()
        except Exception: log.exception("Scheduler cycle failed")
        await asyncio.sleep(15)

async def telegram_callback(update, context):
    q = update.callback_query
    await q.answer()
    parts = q.data.split(":")
    if len(parts) < 2: return
    action, rid = parts[0], parts[-1]
    uid = q.from_user.id
    bundle = load_state(uid)
    state = bundle["state"]
    item = next((x for x in state.get("reminders", []) if str(x.get("id")) == rid), None)
    if not item:
        await q.edit_message_text("This reminder is no longer active.")
        return
    stamp = utcnow().isoformat()
    if action == "done":
        state["reminders"] = [x for x in state["reminders"] if str(x.get("id")) != rid]
        state.setdefault("tombstones", []).append({"kind":"reminders","id":rid,"deletedAt":stamp})
        save_state(uid, state)
        await q.edit_message_text("✅ Reminder completed.")
    elif action == "snooze":
        mins = int(parts[1])
        item["when"] = (utcnow() + timedelta(minutes=mins)).isoformat()
        item["notified"] = False
        item["updatedAt"] = stamp
        save_state(uid, state)
        await q.edit_message_text(f"💤 Snoozed for {mins} minutes.")

@asynccontextmanager
async def lifespan(app: FastAPI):
    bot_app = Application.builder().token(TOKEN).build()
    bot_app.add_handler(CommandHandler("start", start))
    bot_app.add_handler(CommandHandler("link", link_command))
    bot_app.add_handler(CallbackQueryHandler(telegram_callback))
    await bot_app.initialize()
    await bot_app.start()
    await bot_app.updater.start_polling(drop_pending_updates=False)
    scheduler = asyncio.create_task(due_scheduler(bot_app))
    app.state.bot = bot_app
    yield
    scheduler.cancel()
    await bot_app.updater.stop()
    await bot_app.stop()
    await bot_app.shutdown()

app = FastAPI(title="TaskFlow Sync API", version="2.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET","PUT","POST","OPTIONS"], allow_headers=["*"])

def authenticated_user(x_telegram_init_data: str = "", authorization: str = ""):
    if x_telegram_init_data:
        return verify_init_data(x_telegram_init_data)["id"]
    if authorization.startswith("Bearer "):
        raw = authorization[7:].strip()
        with Session() as db:
            row = db.query(DeviceToken).filter_by(token_hash=hash_secret(raw)).first()
            if row: return int(row.telegram_id)
    raise HTTPException(status_code=401, detail="Connect this device using Telegram /link first.")

class PairPayload(BaseModel):
    code: str = Field(min_length=6, max_length=6)

class StatePayload(BaseModel):
    reminders: list = []
    todos: list = []
    tombstones: list = []

@app.get("/health")
def health(): return {"ok": True, "service": "taskflow-sync", "version": "2.0.0"}

@app.post("/api/pair")
def pair(payload: PairPayload):
    code_hash = hash_secret(payload.code)
    with Session() as db:
        row = db.get(PairCode, code_hash)
        if not row or row.used or row.expires_at < time.time():
            raise HTTPException(status_code=400, detail="Code is invalid or expired. Send /link to your Telegram bot for a new code.")
        row.used = 1
        token = secrets.token_urlsafe(40)
        db.add(DeviceToken(token_hash=hash_secret(token), telegram_id=row.telegram_id))
        db.commit()
    return {"token": token, "message": "Device linked. Keep this token private."}

@app.get("/api/state")
def get_state(x_telegram_init_data: str = Header(default=""), authorization: str = Header(default="")):
    uid = authenticated_user(x_telegram_init_data, authorization)
    return load_state(uid)

@app.put("/api/state")
def put_state(payload: StatePayload, x_telegram_init_data: str = Header(default=""), authorization: str = Header(default="")):
    uid = authenticated_user(x_telegram_init_data, authorization)
    return save_state(uid, payload.model_dump())

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("server:app", host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))
