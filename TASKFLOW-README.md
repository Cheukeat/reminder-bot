# TaskFlow Personal PWA

A local-first reminders and to-do PWA in `/taskflow`. Your task data lives in IndexedDB in this browser; export a JSON backup before clearing browser data or moving devices.

## Publish with GitHub Pages

1. Merge the `taskflow-pwa` branch into `main` (or change the workflow trigger to your preferred branch).
2. In repository Settings → Pages, choose **GitHub Actions** as the build and deployment source.
3. The workflow publishes the `taskflow/` directory. The app will be at `https://Cheukeat.github.io/reminder-bot/`.
4. Open the URL on your phone and use the browser's Add to Home Screen / Install option.

## Notifications

The app supports foreground due checks and receives Web Push via its service worker. GitHub Pages cannot run a scheduler or send push messages. For reliable closed-app reminders, deploy a separate HTTPS Web Push service with a VAPID key pair and a durable scheduler. Configure the public VAPID key in Settings, send the copied subscription to that service, and schedule push messages there. Never commit the VAPID private key. Keep task text/data local; send only the minimum reminder payload needed for delivery.

**Limitations in this starter:** local due checks run while the app is active and may be delayed by mobile OS background restrictions. The push server/scheduler is not included or deployed yet. Interval repeats are calculated from the prior scheduled occurrence; missed intervals are not replayed in a burst.

## Features

- Month calendar with scheduled-day markers
- English and Khmer phrase parsing for relative times, tomorrow/today, clock times, and month/day dates
- +5m, +15m, +1h snooze
- One-time, interval, daily, weekly, monthly reminders
- To-do completion/deletion
- IndexedDB local storage and JSON export/import
- Offline app shell and Web Push service-worker receiver
