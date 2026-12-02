# Gin webhook receiver

A small Go receiver for Sent webhooks. It checks the signature over the raw body, stores every event once in SQLite, keeps a current view of each message, and serves an admin API that the Next.js dashboard in `../dashboard` reads. The only write the API allows is resolving an attention item.

## Run

```sh
cp .env.example .env
go run ./cmd/receiver
```

Go 1.26 or later is needed by the dependencies. The build is pure Go and needs no C compiler.

To register a public https address with Sent and save the signing secret into `.env`, set `SENT_DM_API_KEY` first:

```sh
go run ./cmd/cli register https://your-host.example.com
go run ./cmd/cli test
```

## Environment

| Variable | Default | Meaning |
| --- | --- | --- |
| `SENT_DM_WEBHOOK_SECRET` | empty | Signing secret. Empty makes the webhook route answer 503. |
| `SENT_DM_API_KEY` | empty | Used only by the `register` and `test` commands. |
| `ADMIN_TOKEN` | empty | Bearer token for `/api/*`. Empty makes those routes answer 403. |
| `DATABASE_PATH` | `./data/events.db` | SQLite file. |
| `RETENTION_DAYS` | `30` | Events older than this are deleted at startup and every hour. `0` keeps everything. |
| `PORT` | `8080` | HTTP port. |
| `ALERT_WEBHOOK_URL` | empty | Slack incoming webhook compatible address that receives alerts. Empty switches alerts off. It must start with `https://`, or with `http://` when the host is `localhost`, `127.0.0.1` or `[::1]`. Any other value stops the server at startup. The address is never logged or returned by the API. |
| `ALERT_RETRY_ATTEMPTS` | `5` | Delivery attempts per alert, from 1 to 20. |
| `ALERT_BACKOFF_MS` | `5000` | Wait after the first failed attempt, from 0 to 3600000. It doubles after each further failure and stops growing at one hour. |
| `ALERT_TIMEOUT_MS` | `10000` | Time limit for one delivery attempt, from 100 to 60000. |

A variable already set in the process environment wins over `.env`, even when it is empty.

## Alerts

When `ALERT_WEBHOOK_URL` is set, the receiver queues one alert in the `outbox` table for each of these events, in the same transaction that stores the event:

- A message that fails, is blocked or is filtered, when the event changed the stored message. A late or older event queues nothing.
- A new reply that is not a keyword such as STOP or HELP.
- An opt out or opt in that changed the stored consent. An older event queues nothing.

A duplicate delivery queues nothing. Phone numbers are masked in the text, for example `+1******0100`, so an alert reads `Message failed (8ba7b830-9dad-11d1-80b4-00c04fd430c8) to +1******0100 on sms. DELIVERY_003: No sender number is active.` Reply text is sent as received.

A background goroutine posts `{"text": "..."}` to the address, one alert at a time, and never follows a redirect. A status outside 200 to 299, a timeout or a network error counts as a failure. The alert is retried with doubling backoff until `ALERT_RETRY_ATTEMPTS` is used up, then it is marked as failed. The webhook route never waits for this worker, so a slow or broken alert address does not change any webhook answer. Pending alerts survive a restart. If the process stops during a delivery, that alert is sent again after about `ALERT_TIMEOUT_MS` plus one second.

## Attention list and refused deliveries

`GET /api/attention` lists messages that are failed, blocked or filtered and replies that are not keywords, minus the ones you resolved, together with the outbox counts. `POST /api/attention/{id}/resolve` hides an item, for example `/api/attention/message:8ba7b830-9dad-11d1-80b4-00c04fd430c8/resolve`. A new failure event for the same message shows it again. Replies stay resolved.

`GET /api/refused` returns the last 50 deliveries that `POST /webhooks/sent` refused, newest first. Each entry holds the time, the error code, the check that failed, the signature version, the names of the webhook headers, the body size and the clock skew in seconds. It never holds the body, a signature or a header value. The list is kept in memory and is empty after a restart.

## Where to add your own logic

Edit `Process` in `internal/handlers/process.go`. It runs for every verified, new event inside the same SQLite transaction that stored it. The default code projects message status, saves replies and records opt outs. The alert is queued at the end of `Process`, so you can add your own side effects before it. If `Process` returns an error the event is rolled back and the receiver answers 500, so Sent retries it.

## Layout

- `cmd/receiver`: server entry point and routing.
- `cmd/cli`: `register` and `test` commands that use the official Go SDK.
- `internal/config`: environment and `.env` loading.
- `internal/db`: schema, connection settings and the `BEGIN IMMEDIATE` helper.
- `internal/verify`: timestamp window and signature check.
- `internal/handlers`: webhook route, your `Process` function and shared middleware.
- `internal/outbox`: alert texts, the outbox insert and the background delivery worker.
- `internal/refused`: the in memory list of refused deliveries.
- `internal/admin`: the `/api/*` routes.
- `internal/retention`: hourly pruning of old events.

## Checks

```sh
go vet ./...
gofmt -l .
```
