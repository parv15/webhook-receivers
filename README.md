<p align="center">
  <img src="docs/banner.svg" alt="Webhook receivers for the Sent API in Express, FastAPI and Gin, with a Next.js dashboard" width="100%">
</p>

# Webhook Receivers for the Sent API

This repository holds three small webhook receivers for the [Sent](https://sent.dm) messaging API, one each in Express, FastAPI and Gin, plus a Next.js dashboard that shows what any of them has stored. Every receiver verifies the signature over the raw body, stores each event once, keeps the latest status of every message and answers in the way that lets Sent retry safely. Copy the one that matches your stack, or run all three and compare them.

<p>
  <a href="https://github.com/parv15/webhook-receivers/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/parv15/webhook-receivers/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Express 5" src="https://img.shields.io/badge/Express-5-000000?logo=express&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white">
  <img alt="Gin" src="https://img.shields.io/badge/Gin-00ADD8?logo=go&logoColor=white">
  <img alt="Next.js 16" src="https://img.shields.io/badge/Next.js-16-000000?logo=nextdotjs&logoColor=white">
  <img alt="License MIT" src="https://img.shields.io/badge/license-MIT-green.svg">
</p>

**Key Sent integration files**

- [`express/src/verify.ts`](express/src/verify.ts), [`fastapi/receiver/verify.py`](fastapi/receiver/verify.py) and [`gin/internal/verify/verify.go`](gin/internal/verify/verify.go) check the webhook signature.
- [`express/src/handlers.ts`](express/src/handlers.ts), [`fastapi/receiver/handlers.py`](fastapi/receiver/handlers.py) and [`gin/internal/handlers/process.go`](gin/internal/handlers/process.go) apply each event.
- [`express/src/cli.ts`](express/src/cli.ts), [`fastapi/receiver/cli.py`](fastapi/receiver/cli.py) and [`gin/cmd/cli/main.go`](gin/cmd/cli/main.go) register the webhook and ask Sent for a test delivery through the official SDKs.

## Why this repo exists

Sent's docs explain how webhooks are signed, retried and ordered, and they say the SDKs do not verify incoming webhooks for you. Every team that wants delivery status or replies therefore writes the same code by hand: check the signature on the raw body, refuse old requests, ignore duplicates and handle events that arrive out of order. The mistakes are easy to make and hard to notice, because the app still seems to work. A forged event can mark a message delivered, and a retried event can send a customer a second text.

This repository is a tested reference for that code, in the language you already use, so that you can copy it instead of writing it from the docs.

**Use it when** you want to know whether a text arrived, show customers where their message went, handle replies and STOP requests, or learn what a correct receiver looks like before you write your own.

**You can skip it when** you only send messages and never read their status, or when your platform already verifies Sent's signatures for you.

What you get that a code snippet does not: three receivers that behave the same way and pass the same black-box suite, a message status that stays correct when events arrive late or twice, a dashboard that shows what actually happened to each message, and commands that register the webhook and ask Sent for a test delivery.

The suite in `tests/` starts each receiver as a subprocess and runs 566 cases against it, 1,696 in total, covering signature edge cases, timestamps, malformed bodies, the message projection, replies and opt outs, the admin API, the commands against a local fake Sent API, shutdown, busy databases and eight parallel deliveries. The dashboard has 172 more tests under `npm test`. CI runs both.

## The problem

A webhook endpoint is a public URL that changes your data. If it does not verify signatures, anyone who finds the address can forge a `delivered` event. If it is not idempotent, one retry sends a second confirmation to a customer. If it parses the body before checking the signature, a harmless looking change in whitespace makes every valid request fail. Sent's docs describe each rule, but the SDKs do not verify inbound webhooks, so every team writes this code by hand.

## What this repo solves

| Problem | How the receivers handle it |
| --- | --- |
| Forged events | The signature is an HMAC-SHA256 over `id.timestamp.body`, computed on the raw bytes and compared in constant time. |
| Replayed requests | A timestamp more than 300 seconds from now, in either direction, is refused. |
| Retries after a slow answer | The event id is stored in the same transaction as its effects, so a duplicate answers 200 and changes nothing. |
| A crash halfway through | The transaction rolls back and the receiver answers 500, so the event is not stored and Sent delivers it again. |
| Events arriving out of order | The message status follows event time, a delivered message never moves back and a reroute ends on the channel that delivered. |
| Two signatures after a secret rotation | Any matching token in the signature header is accepted. |
| Old and new webhook versions | Version 2 headers (`webhook-*`) and version 1 headers (`X-Webhook-*`) are both understood. |
| Replies that are only STOP | Compliance keywords are stored and flagged, and the receiver leaves them to Sent. |
| Knowing what arrived | A Next.js dashboard lists events, messages, replies and opt outs with a timeline for each message. |

**Contents:** [Why this repo exists](#why-this-repo-exists) · [Demo](#demo) · [How it works](#how-it-works) · [The three receivers](#the-three-receivers) · [Quick start](#quick-start) · [Screenshots](#screenshots) · [What each event does](#what-each-event-does) · [Key integration points](#key-integration-points) · [Failure behavior](#failure-behavior) · [Configuration](#configuration) · [API](#api) · [Project layout](#project-layout) · [Deploying](#deploying) · [Security design](#security-design) · [FAQ](#faq)

## Demo

<p align="center">
  <img src="docs/demo.gif" alt="A scroll through the Next.js dashboard: the overview with receiver status and totals, the message list, the timeline of a message that failed on WhatsApp and was delivered by SMS, a failed message with its reason code, the replies with a flagged STOP, a payload dialog and the sign in page" width="100%">
</p>

The recording was captured from the running dashboard. The events are sample data for a fictional shop that I posted to a real receiver in the same signed format Sent uses, because the Sent account behind the live tests has no WhatsApp channel. The live checks below used real deliveries.

## How it works

Every receiver exposes the same HTTP contract and the same SQLite schema, so the dashboard and the tests do not care which one runs.

<p align="center">
  <img src="docs/flow.svg" alt="Sequence of one webhook: Sent posts a signed request, the receiver checks the headers, time and signature, opens a transaction and inserts the event id, updates the message, reply and opt out tables, commits and answers 200, while an error rolls back and answers 500 so Sent retries. The dashboard reads the stored data through the admin API." width="100%">
</p>

1. Sent posts the event to `/webhooks/sent` with the `webhook-id`, `webhook-timestamp` and `webhook-signature` headers.
2. The receiver refuses the request when the secret is missing, the body is over 1 MiB, a header is missing, the timestamp is outside the window or no signature matches.
3. It opens one SQLite transaction with `BEGIN IMMEDIATE` and inserts the event. A duplicate id rolls back and answers `{"result": "duplicate"}`.
4. It updates the message projection, the replies table or the opt outs table, depending on the event.
5. It commits and answers `{"result": "processed"}`. Any exception rolls the whole transaction back and answers 500.
6. The dashboard reads the stored data through the admin API with a bearer token that never reaches the browser.

## The three receivers

| | Express | FastAPI | Gin |
| --- | --- | --- | --- |
| Language | TypeScript on Node 22.13 or later | Python 3.12 or later | Go 1.26 or later |
| SQLite | `node:sqlite` | standard library `sqlite3` | `modernc.org/sqlite`, no cgo |
| Official SDK, used by the CLI | `@sentdm/sentdm` | `sentdm` | `sent-dm-go` |
| Default port | 3000 | 8000 | 8080 |
| Checks | `tsc` and Biome | Ruff and mypy in strict mode | `go vet` and `gofmt` |
| Where your logic goes | `src/handlers.ts` | `receiver/handlers.py` | `internal/handlers/process.go` |

Each folder is a complete app with its own README, `.env.example` and `Dockerfile`. Nothing is shared between them at run time.

## Prerequisites

You need a [Sent](https://app.sent.dm) account with an API key, and one of: Node 22.13 or later, Python 3.12 or later, or Go 1.26 or later. The receiver needs a public HTTPS address to receive real events. For local work, use a tunnel such as ngrok.

## Quick start

Pick a stack. FastAPI is shown first, and the other two follow the same steps.

```bash
git clone https://github.com/parv15/webhook-receivers.git
cd webhook-receivers/fastapi
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
cp .env.example .env
```

Open `.env` and set `SENT_DM_API_KEY` and `ADMIN_TOKEN`. Then start the receiver, expose it and register it with Sent:

```bash
.venv/bin/python -m receiver
ngrok http 8000
.venv/bin/python -m receiver.cli register https://YOUR-TUNNEL.ngrok-free.dev
```

`register` creates the webhook at `/webhooks/sent` and writes the signing secret into `.env`. Restart the receiver so that it reads the secret, then ask Sent for a test delivery:

```bash
.venv/bin/python -m receiver.cli test
```

For Express, run `npm install`, then `npm run dev`, `npm run register -- https://YOUR-TUNNEL.ngrok-free.dev` and `npm run test:delivery`. For Gin, run `go run ./cmd/receiver`, `go run ./cmd/cli register https://YOUR-TUNNEL.ngrok-free.dev` and `go run ./cmd/cli test`.

To see the data, start the dashboard in a second terminal:

```bash
cd ../dashboard
cp .env.example .env
npm install
npm run dev
```

Set `RECEIVER_URL`, the same `ADMIN_TOKEN` and a `DASHBOARD_PASSWORD` in its `.env`, then open <http://localhost:3000>.

### What you will see in the terminal

Starting a receiver before it has a secret or a token prints two plain warnings, and the receiver still runs:

```text
SENT_DM_WEBHOOK_SECRET is not set. The webhook route answers 503 until you run the register command and restart.
ADMIN_TOKEN is not set. The admin API and the dashboard stay switched off.
```

Registering and testing the FastAPI receiver:

```text
$ .venv/bin/python -m receiver.cli register https://YOUR-TUNNEL.ngrok-free.dev
Webhook registered: https://YOUR-TUNNEL.ngrok-free.dev/webhooks/sent
The signing secret was saved to .env as SENT_DM_WEBHOOK_SECRET.
$ .venv/bin/python -m receiver.cli test
Test delivery sent to https://YOUR-TUNNEL.ngrok-free.dev/webhooks/sent. Test event queued for delivery
```

Without a secret the receiver answers every webhook with 503 `secret_not_configured`, so a missing setting is visible instead of silently accepting events.

## Live checks

All three receivers were registered with a real Sent account through their own `register` commands, one after the other behind the same tunnel. Each one answered the `test` command, then received a real text sent to a verified number and stored `message.queued`, `message.routed`, `message.sent` and `message.delivered` as version 2 deliveries, ending with the message as `DELIVERED`. The webhooks were deleted afterwards. The account has no WhatsApp channel, so a real WhatsApp to SMS reroute was not run. The reroute is covered by tests that post the same sequence of signed events.

## Screenshots

The screenshots come from the running dashboard with sample data for a fictional shop.

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/overview.png" alt="Dashboard overview with the receiver status, the totals and the events table"></td>
    <td width="50%"><img src="docs/screenshots/messages.png" alt="Message list with a status for each message and the reason code for failed ones"></td>
  </tr>
  <tr>
    <td align="center">The overview shows the receiver status and every stored event.</td>
    <td align="center">The message list shows the latest status of each message.</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/route-timeline.png" alt="Timeline of a message that failed on WhatsApp and was delivered by SMS"></td>
    <td width="50%"><img src="docs/screenshots/failed-message.png" alt="A failed message with the reason code DELIVERY_003 and its reason"></td>
  </tr>
  <tr>
    <td align="center">A reroute shows the failed WhatsApp route and the SMS route that delivered.</td>
    <td align="center">A failed message keeps its reason code and reason.</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/replies.png" alt="Inbound replies with STOP and HELP flagged as compliance keywords"></td>
    <td width="50%"><img src="docs/screenshots/payload.png" alt="Dialog with the parsed payload of a call event"></td>
  </tr>
  <tr>
    <td align="center">Replies flag the keywords that Sent handles itself.</td>
    <td align="center">Any event opens its parsed payload.</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/sign-in.png" alt="Dashboard sign in page"></td>
    <td width="50%" align="center"><img src="docs/screenshots/mobile.png" alt="The dashboard overview on a phone" width="260"></td>
  </tr>
  <tr>
    <td align="center">The dashboard sits behind a password because it shows phone numbers.</td>
    <td align="center">The pages stack into cards on a phone.</td>
  </tr>
</table>

## What each event does

| Event | What the receiver does |
| --- | --- |
| `message.queued`, `routed`, `sent`, `delivered`, `read`, `failed`, `filtered`, `blocked`, `scheduled`, `cancelled` | Stores the event and updates the message row. Failed, filtered and blocked events keep `reason_code` and `reason`. |
| `message.received` | Stores the event and adds a row to `replies`, with `compliance_keyword` set for stop, cancel, unsubscribe, quit, end, start, unstop, subscribe, help and info. |
| `contact.opt_out` | Stores the event and records the contact's latest choice in `opt_outs`. An older event never overwrites a newer one. |
| `templates.*`, `channel.*`, `link.*`, `call.*` and anything new | Stores the event only. |

Message statuses follow event time. A later event replaces an earlier one, a `DELIVERED` message can become `READ` and never goes back, and a `QUEUED` event after a `FAILED` one, which is how a reroute starts, replaces the failure.

## Key integration points

The signature scheme is the same in every language. The secret is base64, not text, and the signed content is the id, the timestamp and the exact body bytes, joined by dots ([`express/src/verify.ts`](express/src/verify.ts), [`fastapi/receiver/verify.py`](fastapi/receiver/verify.py), [`gin/internal/verify/verify.go`](gin/internal/verify/verify.go)):

```ts
const key = Buffer.from(secret.slice('whsec_'.length), 'base64');
const mac = createHmac('sha256', key);
mac.update(`${signedId}.${timestamp}.`);
mac.update(rawBody);
const expected = Buffer.from(`v1,${mac.digest('base64')}`);
```

```python
key = base64.b64decode(secret.removeprefix("whsec_"), validate=True)
signed = f"{delivery.signed_id}.{delivery.timestamp}.".encode() + body
digest = hmac.new(key, signed, hashlib.sha256).digest()
```

```go
mac := hmac.New(sha256.New, key)
mac.Write([]byte(id + "." + timestamp + "."))
mac.Write(body)
expected := []byte("v1," + base64.StdEncoding.EncodeToString(mac.Sum(nil)))
```

The event and everything it changes live in one transaction, which is what makes retries safe. This is the FastAPI version, shortened from [`fastapi/receiver/main.py`](fastapi/receiver/main.py):

```python
con.execute("BEGIN IMMEDIATE")
cursor = con.execute(
    "INSERT INTO events (id, field, event, message_id, event_timestamp, received_at,"
    " signature_version, body) VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO NOTHING",
    (event_id, field, event_name, message_id, event_at, received_at, version, body),
)
if cursor.rowcount == 0:
    con.execute("ROLLBACK")
    return "duplicate"
apply_event(con, field, event_name, payload, event_at, received_at)
con.execute("COMMIT")
return "processed"
```

## Failure behavior

| What goes wrong | What the receiver does |
| --- | --- |
| `SENT_DM_WEBHOOK_SECRET` is empty | Answers 503 `secret_not_configured` before reading the body. |
| A header is missing | Answers 400 `missing_headers`. |
| The timestamp is not an integer | Answers 400 `invalid_timestamp`. |
| The timestamp is more than 300 seconds off | Answers 401 `timestamp_out_of_range`. |
| No signature matches, including a body changed by one byte | Answers 401 `signature_mismatch` and stores nothing. |
| The body is not a JSON object with a string `field` | Answers 400 `invalid_payload` after the signature check and stores nothing. |
| The body is over 1 MiB | Answers 413 `payload_too_large`. |
| The JSON is not valid UTF-8, holds `NaN` or is nested deeper than 64 levels | Answers 400 `invalid_payload` after the signature check and stores nothing. Answering 500 would make Sent retry it forever. |
| A query parameter is malformed or repeated | Answers 400 `invalid_query`. |
| The same event arrives again, even 16 times at once | Processes it once and answers `duplicate` for the rest. |
| Your handler throws | Rolls back, stores nothing and answers 500 `processing_failed`. The retry is processed normally. |
| Events arrive out of order | The message keeps the newest state, and a delivered message never moves back. |
| The secret was just rotated | Accepts a header with two signatures when either one matches. |
| Old events pile up | Events older than `RETENTION_DAYS` are deleted at startup and every hour. |
| The database is locked by another request | Waits up to 5 seconds before failing the request. |

Sent retries a version 2 webhook after 5 seconds, 5 minutes, 30 minutes and 2 hours, and it turns the webhook off after ten events in a row fail. Answer 2xx whenever the event is stored, and answer a non 2xx status only when it is not.

## Security design

The webhook route only trusts the signature. It checks the secret and the size before it reads the body, and it verifies the signature before it parses the JSON. Token and signature comparisons are constant time.

The admin API needs `Authorization: Bearer <ADMIN_TOKEN>`, and it stays switched off with 403 `admin_disabled` while the token is empty. The dashboard keeps that token on its server, signs users in with a password and an `HttpOnly` session cookie, and rate limits wrong passwords.

Stored events contain phone numbers and message text. Serve the receiver over HTTPS, keep the tokens private and lower `RETENTION_DAYS` when you do not need history. `.env` and the database files are in `.gitignore`, and [SECURITY.md](SECURITY.md) explains how to report a vulnerability.

## Configuration

All settings are environment variables, usually kept in `.env`. A variable that is already set in the environment, even with an empty value, wins over `.env`. Each folder has its own `.env.example`.

| Variable | Default | Where | Description |
| --- | --- | --- | --- |
| `SENT_DM_WEBHOOK_SECRET` | empty | receivers | Signing secret, written by `register`. Empty means 503 on the webhook route. |
| `SENT_DM_API_KEY` | empty | receivers | API key for the `register` and `test` commands only. |
| `ADMIN_TOKEN` | empty | receivers, dashboard | Bearer token for `/api/*`. The dashboard needs the same value. |
| `DATABASE_PATH` | `./data/events.db` | receivers | SQLite file. The folder is created when missing. |
| `RETENTION_DAYS` | `30` | receivers | Days to keep events, from 0 to 36500. `0` keeps everything. |
| `PORT` | 3000, 8000 or 8080 | receivers, dashboard | HTTP port, from 1 to 65535. |
| `RECEIVER_URL` | `http://localhost:8000` | dashboard | Address of the receiver to show. |
| `DASHBOARD_PASSWORD` | empty | dashboard | Password for the dashboard. Empty shows a setup message only. |

## API

The webhook and health routes are open. Everything under `/api` needs the bearer token.

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/healthz` | Liveness check. |
| `GET` | `/` | Names the service and the stack. |
| `POST` | `/webhooks/sent` | Receives Sent webhooks. |
| `GET` | `/api/events` | Stored events, newest first. Filter with `field` or `messageId`, page with `limit` and `before`. |
| `GET` | `/api/messages` | The latest status of every message. |
| `GET` | `/api/messages/:id` | One message and its events, oldest first. |
| `GET` | `/api/replies` | Inbound texts with the compliance keyword flag. |
| `GET` | `/api/opt-outs` | The latest opt out choice of each contact. |
| `GET` | `/api/stats` | Totals and a count per event family. |

```bash
curl -H "Authorization: Bearer $ADMIN_TOKEN" "http://localhost:8000/api/events?limit=5&field=message"
```

Every error has the same shape, `{"error": "A plain sentence.", "code": "snake_case"}`, in all three receivers.

## Project layout

```text
express/
  src/verify.ts        Signature check
  src/handlers.ts      Event handlers, where your logic goes
  src/app.ts           Routes, size limit and the webhook transaction
  src/admin.ts         Admin API
  src/cli.ts           register and test commands
  src/db.ts            SQLite schema and connection
  src/retention.ts     Hourly pruning of old events
fastapi/
  receiver/verify.py   Signature check
  receiver/handlers.py Event handlers, where your logic goes
  receiver/main.py     Routes, size limit and the webhook transaction
  receiver/admin.py    Admin API
  receiver/cli.py      register and test commands
  receiver/db.py       SQLite schema and connection
gin/
  internal/verify/     Signature check
  internal/handlers/   Webhook route and event handlers, where your logic goes
  internal/admin/      Admin API
  cmd/receiver/        The server
  cmd/cli/             register and test commands
dashboard/             Next.js dashboard for any of the three
tests/                 Black-box suite that starts each receiver as a subprocess
docs/                  Banner, diagram, screenshots and the demo recording
scripts/lint_prose.py  Prose check used by CI
render.yaml            Render blueprint for the FastAPI receiver and the dashboard
```

Each receiver keeps its verifier, its handlers, its admin routes and its retention job in separate files, so you can copy only the part you need. The folder READMEs list them.

## Deploying

### One click on Render

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/parv15/webhook-receivers)

The button reads `render.yaml` and creates two services: the FastAPI receiver and the dashboard. The receiver runs on the Starter plan with a 1 GB disk, because SQLite needs a disk that survives restarts, and the free plan has neither a disk nor an always-on process. The dashboard runs on the free plan, so its first page load after a quiet period is slow.

1. Click the button. Render asks for `SENT_DM_API_KEY` and `DASHBOARD_PASSWORD`. Leave `SENT_DM_WEBHOOK_SECRET` empty for now.
2. After the first deploy, copy the address of `webhook-receiver`, for example `https://webhook-receiver-abcd.onrender.com`.
3. On your own machine, follow Quick start with the same API key and run `register` with that address. It prints the webhook it created and writes the signing secret into your local `.env`.
4. Copy `SENT_DM_WEBHOOK_SECRET` from that `.env` into the `webhook-receiver` environment on Render. Render redeploys and the webhook route starts verifying signatures.
5. Open the `webhook-dashboard` address and sign in with `DASHBOARD_PASSWORD`. The dashboard already knows the receiver address and the admin token, because the blueprint connects them.

The blueprint needs a Render account. The receiver runs on the Starter plan because it needs a disk, and the Express and Gin receivers are not part of the button. Use their Dockerfiles for those.

### Anywhere else

Each folder builds with its own `Dockerfile`. Run one receiver and the dashboard side by side, give the receiver a persistent volume for `DATABASE_PATH`, put both behind HTTPS and make your proxy set `X-Forwarded-For` so that the dashboard rate limits the real client address. Register the public address of the receiver with the `register` command.

Each image builds and starts, and each receiver answered a signed delivery and showed the stored message through the admin API. The Dockerfiles run the server as the main process, so `docker stop` reaches it and lets in-flight requests finish.

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) for the checks to run before a pull request and [SECURITY.md](SECURITY.md) for reporting a vulnerability. The project is under the [MIT License](LICENSE).

## FAQ

Why does each receiver have its own folder instead of a shared library?
These are starters that people copy into their own projects. A shared library would make you copy two things and learn a third.

Why SQLite?
It keeps the starter to one file and gives real transactions. Switching to Postgres means changing `db` in your copy, and the transaction shape stays the same.

Why answer after the work instead of acknowledging first?
The work is a few indexed writes, so it finishes in milliseconds. Doing it before answering means a failure becomes a 500 and Sent retries, instead of an event being lost after a 200.

Can I run the receiver without the dashboard?
Yes. The dashboard only reads the admin API, and the receiver works on its own.

Do I need WhatsApp or RCS to use this?
No. The receivers handle events from every channel, and they work with only SMS connected.

How do I add my own logic?
Edit the handler file named in the table above. Your code runs inside the transaction that stores the event, so a failure there rolls the event back and Sent retries it.
