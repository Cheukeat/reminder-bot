# TaskFlow Sync backend

FastAPI service for the TaskFlow PWA and Telegram Mini App.

## Deploy on Render
- Root directory: `taskflow_server`
- Runtime: Docker
- Health check: `/health`
- Environment variables:
  - `TOKEN`: Telegram bot token
  - `WEBAPP_URL`: published Telegram Mini App URL
  - `DATABASE_URL`: managed PostgreSQL internal connection string

Stop any older bot polling service before deploying this one; a Telegram bot token can only have one active long-polling consumer.

See [../TASKFLOW-SYNC-SETUP.md](../TASKFLOW-SYNC-SETUP.md) for the complete pairing and client configuration instructions.

## Endpoints
- `GET /health`
- `POST /api/pair` — exchange one-time Telegram `/link` code for a PWA device token
- `GET /api/state` — fetch the shared state (Telegram `X-Telegram-Init-Data` or PWA bearer token)
- `PUT /api/state` — merge reminders, todos, and deletion tombstones

The phone's IndexedDB remains the PWA's primary local database. PostgreSQL stores the shared synchronization copy and reminder schedules.
