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

A `.env` file in the working directory is read when present. Variables already set in the environment win.

## Layout

- `receiver/main.py`: the app, the webhook route and the JSON error responses.
- `receiver/verify.py`: header parsing, timestamp window and signature check.
- `receiver/handlers.py`: what happens to each event. Add your own logic in `apply_event`. It runs inside the same transaction that stores the event, so an exception there rolls everything back and Sent retries the delivery.
- `receiver/db.py`: schema and time helpers.
- `receiver/admin.py`: the `/api/*` routes used by the dashboard.
- `receiver/retention.py`: event pruning.
- `receiver/cli.py`: the `register` and `test` commands.
