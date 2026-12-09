# TaskFlow Telegram + Web sync rollout

## What is included in this branch
- `taskflow/telegram.html`: Telegram Mini App UI for reminders and to-dos.
- `taskflow_server/`: FastAPI service, Telegram Mini App initData validation, PostgreSQL/SQLite state store, bot /start Mini App button, Telegram reminder scheduler, Done and snooze callbacks.
- Existing `taskflow/` PWA and Telegram bot source remain unchanged.

## Important current integration boundary
This is the **Telegram shared-state backend + Mini App first phase**. The existing PWA still reads/writes its own IndexedDB database. It is not yet synchronized with the Telegram database. The next integration step is a secure device-pairing flow (Telegram-issued one-time code) and a PWA sync adapter. Do not treat the website and Mini App as synchronized until that is implemented.

## Deploy
1. Create a Render Web Service from this repo with root directory `taskflow_server`.
2. Use Docker deployment (Dockerfile is included).
3. Attach a managed PostgreSQL database and set `DATABASE_URL` to its internal URL.
4. Set `TOKEN` to the existing bot token.
5. Set `WEBAPP_URL` to `https://cheukeat.github.io/reminder-bot/taskflow/telegram.html`.
6. Deploy and verify `https://YOUR-SERVICE.onrender.com/health` returns JSON with `ok: true`.
7. Open `taskflow/telegram.html` and replace the `API_URL` placeholder with your Render service URL, then commit that edit.
8. In BotFather, configure the Mini App domain to `cheukeat.github.io`.
9. Stop the old Render bot worker before starting this new service. Both cannot poll the same Telegram bot token concurrently.
10. Open your bot in Telegram and send `/start`, then tap Open TaskFlow.

## Security
- Never commit the Telegram bot token, database password, or private keys.
- Mini App requests are authenticated by validating Telegram's signed `initData` server-side.
- Use HTTPS and PostgreSQL in production. SQLite on an ephemeral host is not durable.
