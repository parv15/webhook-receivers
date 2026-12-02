# Webhook receiver dashboard

A Next.js dashboard that shows what a Sent webhook receiver has stored. It works the same with the Express, FastAPI and Gin receivers in this repository because it only calls the receiver's `/healthz`, `/` and `/api/*` routes.

Pages:

- `/` shows the totals, the receiver status and a live table of events with a family filter, "Load older events" and a dialog with the parsed payload.
- `/messages` lists every message with its status. `/messages/<id>` shows the timeline of its events and its current channel, reason code and reason.
- `/replies` lists inbound texts and flags compliance keywords such as STOP.
- `/opt-outs` lists the latest opt out choice of each contact.
- `/attention` lists failed, blocked and filtered messages and replies that are not STOP or HELP. The `Mark handled` button removes an item from the list. A line above the list shows the alert outbox counts and the last error, or says that alerts are off.
- `/refused` lists the last refused webhook deliveries with the check that refused each one, the header names, the body size and the clock skew. It also explains each code.

## Run

Start one of the receivers first and set `ADMIN_TOKEN` on it. Then:

```sh
cp .env.example .env
npm install
npm run dev
```

Open http://localhost:3000 and sign in with `DASHBOARD_PASSWORD`. For a production build run `npm run build` and `npm start`, or build the `Dockerfile` and pass the variables below to the container.

## Environment

| Variable | Default | Meaning |
| --- | --- | --- |
| `RECEIVER_URL` | `http://localhost:8000` | Address of the receiver. A value without `http://`, such as `receiver:10000`, is read as `http://receiver:10000`. |
| `ADMIN_TOKEN` | empty | The receiver's `ADMIN_TOKEN`. It stays on the dashboard server and is never sent to the browser. |
| `DASHBOARD_PASSWORD` | empty | Password for the dashboard. While it is empty every page shows a setup message, because the data includes phone numbers. |
| `PORT` | `3000` | HTTP port. |

A variable that is already set in the process environment wins over `.env`.

## How it works

- Server components fetch the receiver directly with the bearer token. The live parts of each page poll `/api/receiver/<path>` every 5 seconds. That route needs a session and forwards `GET` for `events`, `messages`, `messages/<id>`, `replies`, `opt-outs`, `stats`, `attention` and `refused` with their query string. It also forwards `POST attention/<id>/resolve` for ids that start with `message:` or `reply:`, and it rejects that request when an `Origin` header names a different host.
- Sign in sets a signed `HttpOnly` cookie that lasts 12 hours. After 5 wrong passwords within 5 minutes a client address gets a 429. The address comes from `X-Forwarded-For`, so run the dashboard behind a proxy that sets it.
- When the receiver is down, rejects the token or has no `ADMIN_TOKEN`, the pages say so and name the setting to fix.
- Times are shown in `America/New_York`. Change `TIME_ZONE` in `lib/format.ts` to use another zone.

## Layout

- `app/` has the pages, the sign in and sign out routes, the `/api/receiver` proxy and `globals.css`.
- `components/` has the page sections. `Overview.tsx` is the events table with its filter and polling.
- `lib/env.ts` reads the environment, `lib/session.ts` handles the cookie and the sign in limit, `lib/receiver.ts` calls the receiver, `lib/live.ts` does the polling in the browser and `lib/types.ts` holds the response shapes.

## Checks

`npm run check` runs `tsc --noEmit` and `biome check`.
