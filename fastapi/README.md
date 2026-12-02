# FastAPI webhook receiver

A small FastAPI app that receives Sent webhooks, checks the signature, stores every event in SQLite and keeps a current view of messages, replies and opt outs. The `dashboard/` folder shows its data.

## Run

```
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
cp .env.example .env
.venv/bin/python -m receiver
```

Register the public HTTPS address of this app with Sent and test it:

```
.venv/bin/python -m receiver.cli register https://your-address.example
.venv/bin/python -m receiver.cli test
```

Check the code with `ruff check .`, `ruff format --check .` and `mypy receiver`.

## Environment

| Variable | Default | Meaning |
| --- | --- | --- |
| `SENT_DM_WEBHOOK_SECRET` | empty | Signing secret. Empty means the webhook route answers 503. |
| `SENT_DM_API_KEY` | empty | Used only by the `register` and `test` commands. |
| `ADMIN_TOKEN` | empty | Bearer token for `/api/*`. Empty means those routes answer 403. |
| `DATABASE_PATH` | `./data/events.db` | SQLite file. |
| `RETENTION_DAYS` | `30` | Older events are deleted at startup and every hour. `0` keeps all. |
| `PORT` | `8000` | HTTP port. `python -m receiver` and the Docker image read it. When you start Uvicorn yourself, pass `--port`. |
| `ALERT_WEBHOOK_URL` | empty | Slack compatible incoming webhook address for alerts. Empty means alerts are off. |
| `ALERT_RETRY_ATTEMPTS` | `5` | Attempts per alert, 1 to 20. |
| `ALERT_BACKOFF_MS` | `5000` | Wait after the first failed attempt, doubled each time, capped at one hour. 0 to 3600000. |
| `ALERT_TIMEOUT_MS` | `10000` | Time limit for one request to the alert address, 100 to 60000. |

A `.env` file in the working directory is read when present. Variables already set in the environment win.

## Alerts

Set `ALERT_WEBHOOK_URL` to a Slack incoming webhook address to get a short message when a message fails, is blocked or is filtered, when a patient replies with something other than a keyword such as STOP, and when a contact opts out or back in. Phone numbers are masked in the text, for example `+1******0100`. The address must start with `https://`, or with `http://` when the host is `localhost`, `127.0.0.1` or `[::1]`. The receiver refuses to start with any other address.

Each alert is written to the `outbox` table in the same transaction that stores the event, so a duplicate delivery never sends a second alert. A background worker sends the rows one at a time. A failed attempt is retried with a doubling wait that starts at `ALERT_BACKOFF_MS`, up to `ALERT_RETRY_ATTEMPTS` attempts, and the row is then marked failed. A slow or unreachable alert address never changes the answer to Sent. A row that was in flight when the server stopped is sent again after its lease runs out, so an alert can arrive twice.

`GET /api/attention` lists the failed, blocked and filtered messages and the replies that still need a person, together with the state of the outbox. `POST /api/attention/{id}/resolve` marks one item as handled. A later failure of the same message opens it again. `GET /api/refused` shows the last 50 webhook deliveries the receiver turned away, with the check that failed but never the body, a signature or a header value. That list is kept in memory and is empty after a restart.

## Layout

- `receiver/main.py`: the app, the webhook route and the JSON error responses.
- `receiver/verify.py`: header parsing, timestamp window and signature check.
- `receiver/handlers.py`: what happens to each event. Add your own logic in `apply_event`. It runs inside the same transaction that stores the event, so an exception there rolls everything back and Sent retries the delivery.
- `receiver/db.py`: schema and time helpers. The `outbox` and `resolved` tables are created at every start.
- `receiver/admin.py`: the `/api/*` routes used by the dashboard.
- `receiver/retention.py`: event pruning.
- `receiver/cli.py`: the `register` and `test` commands.
- `receiver/outbox.py`: the alert texts, the outbox insert and the background worker that sends them.
- `receiver/refused.py`: the in memory list of the last 50 refused webhook deliveries.
