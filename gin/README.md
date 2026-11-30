# Gin webhook receiver

A small Go receiver for Sent webhooks. It checks the signature over the raw body, stores every event once in SQLite, keeps a current view of each message, and serves a read only admin API that the Next.js dashboard in `../dashboard` reads.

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

A variable already set in the process environment wins over `.env`, even when it is empty.

## Where to add your own logic

Edit `Process` in `internal/handlers/process.go`. It runs for every verified, new event inside the same SQLite transaction that stored it. The default code projects message status, saves replies and records opt outs. If `Process` returns an error the event is rolled back and the receiver answers 500, so Sent retries it.

## Layout

- `cmd/receiver`: server entry point and routing.
- `cmd/cli`: `register` and `test` commands that use the official Go SDK.
- `internal/config`: environment and `.env` loading.
- `internal/db`: schema, connection settings and the `BEGIN IMMEDIATE` helper.
- `internal/verify`: timestamp window and signature check.
- `internal/handlers`: webhook route, your `Process` function and shared middleware.
- `internal/admin`: the `/api/*` routes.
- `internal/retention`: hourly pruning of old events.

## Checks

```sh
go vet ./...
gofmt -l .
```
