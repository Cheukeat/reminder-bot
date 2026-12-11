# TaskFlow full synchronization setup

This branch adds a local-first PWA + Telegram Mini App sync flow.

## Architecture
- The PWA keeps the primary working copy in IndexedDB on the phone.
- Telegram Mini App authenticates with Telegram's signed `initData`.
- The PWA is linked to the same Telegram account using a one-time `/link` code.
- The backend merges reminders, to-dos, and deletion tombstones by record ID and `updatedAt`.
- PostgreSQL is the shared synchronization copy and notification scheduler store. Export JSON backups from the PWA regularly.

## 1. Merge and publish
Review the pull request for branch `taskflow-full-sync`. Merge it into `main` only after reviewing the changes. GitHub Pages should then publish the updated `/taskflow` PWA and `/taskflow/telegram.html`.

## 2. Deploy the backend on Render
Create a Render Web Service connected to this repository:
- Root directory: `taskflow_server`
- Runtime: Docker (Dockerfile is included)
- Health check path: `/health`
- Attach a managed PostgreSQL database.
- Set environment variable `DATABASE_URL` to the PostgreSQL **internal** connection string.
- Set `TOKEN` to your Telegram bot token (Render environment variable only).
- Set `WEBAPP_URL` to `https://cheukeat.github.io/reminder-bot/taskflow/telegram.html`.

Deploy and check `https://YOUR-SERVICE.onrender.com/health` returns `{"ok":true,...}`.

**Polling conflict:** stop/disable any old Render worker or other process polling this same Telegram bot token before starting this service. Only one polling process can use the token at a time.

## 3. Set the backend URL in the two clients
After Render gives you the service URL, replace the placeholder `https://REPLACE-WITH-YOUR-RENDER-SERVICE.onrender.com` with that exact HTTPS origin in:
- `taskflow/app.js` (`SYNC_API`)
- `taskflow/telegram.html` (`API_URL`)

Commit those two changes to `main` after merging, or make a follow-up deployment commit. Do not add the bot token or database password to either file.

## 4. Configure Telegram Mini App
In @BotFather, configure the Mini App domain as `cheukeat.github.io` and make sure the Web App URL is the URL above. Open your bot and send `/start`; the Open TaskFlow button should launch the Mini App.

## 5. Pair your PWA with Telegram
1. Open your bot in Telegram and send `/link`.
2. The bot returns a one-time six-digit code (valid for 10 minutes).
3. Open the installed TaskFlow PWA.
4. Go to **Backup & settings → Connect Telegram & sync**.
5. Enter the code and press **Connect**.
6. The PWA uploads its existing local tasks and merges them with the Telegram account's tasks.
7. Open the Mini App again; it will show the shared state.

The PWA's device token is stored in that browser's localStorage. Do not share it. Pair each additional browser/device separately using a new `/link` code.

## Sync behavior and limitations
- Local PWA writes are saved to IndexedDB first; sync runs after changes and periodically while the PWA is open.
- Telegram Mini App writes are sent to the backend and other clients pick them up on their next refresh/poll.
- Deletes use tombstones so offline devices do not resurrect deleted records.
- If two devices edit the same record concurrently, the latest `updatedAt` wins. This is automatic last-write-wins, not a full revision-history conflict UI.
- Background Telegram notifications are delivered by the backend scheduler. The backend must remain running.
- Local browser notifications are best-effort and may not fire reliably when the PWA is closed, especially on mobile. Telegram is the reliable reminder channel in this version.
- Keep manual JSON backups. The server is a sync copy, not a replacement for local backup.

## Security
- Keep `TOKEN`, PostgreSQL credentials, and any future push private keys in Render environment variables.
- The Mini App's Telegram signature is verified server-side.
- PWA pairing codes are one-time and expire after 10 minutes; the returned bearer token is a device secret.
- Use HTTPS only.
