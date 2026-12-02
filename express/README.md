# Express receiver

A Sent webhook receiver written with Express 5, TypeScript and the built-in `node:sqlite` module. It verifies signatures, stores every event in SQLite and serves the admin API that the dashboard reads. It needs Node 22.13 or later.

## Run

```
npm install
cp .env.example .env
npm run dev
```

Register the receiver with Sent once it is reachable over HTTPS, then ask Sent for a test delivery:

```
npm run register -- https://your-address.example.com
npm run test:delivery
```

`register` saves the signing secret into `.env`. Restart the receiver afterwards.

For production use `npm run build` and `npm start`, or build the `Dockerfile`.

## Environment

| Variable | Default | Meaning |
| --- | --- | --- |
| `SENT_DM_WEBHOOK_SECRET` | empty | Signing secret. Empty makes the webhook route answer 503. |
| `SENT_DM_API_KEY` | empty | Used only by `register` and `test:delivery`. |
| `ADMIN_TOKEN` | empty | Bearer token for `/api/*`. Empty disables those routes. |
| `DATABASE_PATH` | `./data/events.db` | SQLite file. |
| `RETENTION_DAYS` | `30` | Events older than this are deleted. `0` keeps everything. |
| `PORT` | `3000` | HTTP port. |
| `ALERT_WEBHOOK_URL` | empty | Slack compatible incoming webhook that receives alerts. Empty switches alerts off. It must be `https://`, or `http://` on localhost. |
| `ALERT_RETRY_ATTEMPTS` | `5` | Tries per alert before it is given up. Whole number from 1 to 20. |
| `ALERT_BACKOFF_MS` | `5000` | Wait after the first failed try. It doubles on each further try, up to one hour. Whole number from 0 to 3600000. |
| `ALERT_TIMEOUT_MS` | `10000` | Time limit for one alert request. Whole number from 100 to 60000. |

Values already set in the process environment win over `.env`.

## Where to add your own logic

Edit `handleDelivery` in `src/handlers.ts`. It runs inside the transaction that stores the event. If it throws, the event is not stored, the receiver answers 500 and Sent retries later. The alert outbox row is written as its last step.

## Layout

- `src/server.ts` starts the server.
- `src/app.ts` holds the routes and the webhook checks.
- `src/verify.ts` checks signatures.
- `src/handlers.ts` holds the message, reply and opt out logic.
- `src/admin.ts` serves `/api/*`, including the attention list and the refused deliveries.
- `src/outbox.ts` builds alert texts and runs the background worker that posts them.
- `src/refused.ts` keeps the last 50 refused webhook deliveries in memory.
- `src/db.ts` opens SQLite and creates the tables.
- `src/retention.ts` deletes old events.
- `src/cli.ts` implements `register` and `test`.
- `src/config.ts` reads the environment.
