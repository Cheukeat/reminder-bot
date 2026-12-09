# TaskFlow Sync backend

This service provides Telegram Mini App authentication, shared reminder/To-Do state, and Telegram reminder delivery.

## Deploy as a separate Render Web Service
- Root directory: `taskflow_server`
- Runtime: Docker (or Python)
- Build command (Python): `pip install -r requirements.txt`
- Start command (Python): `python server.py`
- Add a managed PostgreSQL database and set `DATABASE_URL` to its internal connection string.
- Set `TOKEN` to the existing Telegram bot token and `WEBAPP_URL` to the published Mini App URL.
- Health check path: `/health`

**Important:** Stop the old Telegram polling worker before starting this service. Only one process may poll a bot token at a time. Keep the token in Render environment variables, never in GitHub.

## Configure the bot
The bot's `/start` command opens TaskFlow using a Telegram Web App button. In BotFather, configure the Mini App domain to the HTTPS domain hosting the app (for example `cheukeat.github.io`). Use the same bot token in Render.

## API
- `GET /health`
- `GET /api/state` (requires Telegram `initData` in `X-Telegram-Init-Data`)
- `PUT /api/state` (same authentication; accepts `reminders` and `todos` arrays)

Telegram initData is validated server-side with the bot token. The server stores one state document per Telegram user. Scheduler checks due reminders every 20 seconds and sends Telegram messages with Done and snooze buttons.

## Current scope
The Mini App uses this shared state API. The existing standalone PWA still uses its local IndexedDB database until its account-link/sync adapter is connected. Do not assume PWA and Telegram data are synchronized until that final client integration is deployed and tested.
