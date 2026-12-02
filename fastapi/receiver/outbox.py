"""Alert outbox: rows are written inside the delivery transaction and sent by a background worker."""

import asyncio
import logging
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from .config import PSEUDO_CHANNELS, Config
from .db import connect, format_time, now_iso

logger = logging.getLogger("uvicorn.error")
# httpx logs every request URL at INFO level, and the alert address can carry a secret token.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

POLL_SECONDS = 0.25
BATCH_SIZE = 10
LEASE_MARGIN_MS = 1000
MAX_BACKOFF_MS = 3_600_000
MAX_REPLY_CHARS = 200


def mask(phone: str) -> str:
    size = len(phone)
    if size <= 6:
        return "*" * size
    return phone[:2] + "*" * (size - 6) + phone[-4:]


def message_text(kind: str, payload: dict[str, Any]) -> str:
    text = f"Message {kind}"
    message_id = payload.get("message_id")
    if isinstance(message_id, str):
        text += f" ({message_id})"
    phone = payload.get("outbound_number")
    if isinstance(phone, str):
        text += f" to {mask(phone)}"
    channel = payload.get("channel")
    if isinstance(channel, str) and channel.lower() not in PSEUDO_CHANNELS:
        text += f" on {channel}"
    text += "."
    reasons = [
        value for value in (payload.get("reason_code"), payload.get("reason")) if isinstance(value, str) and value
    ]
    if reasons:
        text += " " + ": ".join(reasons)
    return text


def reply_text(payload: dict[str, Any]) -> str:
    body = payload.get("text")
    if not isinstance(body, str):
        body = "(no text)"
    elif len(body) > MAX_REPLY_CHARS:
        body = body[:MAX_REPLY_CHARS] + "..."
    return f"Reply from {mask(str(payload.get('inbound_number')))}: {body}"


def opt_out_text(payload: dict[str, Any]) -> str:
    action = "opted out" if payload.get("opt_out") is True else "opted back in"
    source = payload.get("source")
    detail = f" (source {source})" if isinstance(source, str) else ""
    return f"Contact {mask(str(payload.get('from')))} {action}{detail}."


def build_text(kind: str, payload: dict[str, Any]) -> str:
    if kind == "reply":
        return reply_text(payload)
    if kind == "opt_out":
        return opt_out_text(payload)
    return message_text(kind, payload)


def enqueue(
    con: sqlite3.Connection, event_id: str, kind: str, message_id: str | None, payload: dict[str, Any], received_at: str
) -> None:
    con.execute(
        "INSERT INTO outbox (event_id, kind, message_id, text, created_at, next_attempt_at) VALUES (?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(event_id) DO NOTHING",
        (event_id, kind, message_id, build_text(kind, payload), received_at, received_at),
    )


def after_ms(ms: int) -> str:
    return format_time(datetime.now(UTC) + timedelta(milliseconds=ms))


def due_rows(path: str) -> list[tuple[int, str, str]]:
    con = connect(path)
    try:
        rows = con.execute(
            "SELECT id, event_id, text FROM outbox WHERE sent_at IS NULL AND failed_at IS NULL"
            " AND next_attempt_at <= ? ORDER BY id LIMIT ?",
            (now_iso(), BATCH_SIZE),
        ).fetchall()
        return [(row["id"], row["event_id"], row["text"]) for row in rows]
    finally:
        con.close()


def claim(path: str, row_id: int, timeout_ms: int) -> int | None:
    """Takes a lease on the row and returns its attempt count, or None when another worker got it."""
    con = connect(path)
    try:
        changed = con.execute(
            "UPDATE outbox SET attempts = attempts + 1, next_attempt_at = ?"
            " WHERE id = ? AND sent_at IS NULL AND failed_at IS NULL AND next_attempt_at <= ?",
            (after_ms(timeout_ms + LEASE_MARGIN_MS), row_id, now_iso()),
        ).rowcount
        if changed != 1:
            return None
        return int(con.execute("SELECT attempts FROM outbox WHERE id = ?", (row_id,)).fetchone()[0])
    finally:
        con.close()


def finish(path: str, row_id: int, attempts: int, error: str | None, config: Config) -> None:
    con = connect(path)
    try:
        if error is None:
            con.execute("UPDATE outbox SET sent_at = ?, last_error = NULL WHERE id = ?", (now_iso(), row_id))
        elif attempts >= config.alert_retry_attempts:
            con.execute("UPDATE outbox SET failed_at = ?, last_error = ? WHERE id = ?", (now_iso(), error, row_id))
        else:
            delay = min(config.alert_backoff_ms * 2 ** (attempts - 1), MAX_BACKOFF_MS)
            con.execute(
                "UPDATE outbox SET next_attempt_at = ?, last_error = ? WHERE id = ?", (after_ms(delay), error, row_id)
            )
    finally:
        con.close()


async def post_alert(client: httpx.AsyncClient, config: Config, text: str) -> str | None:
    """Returns None on success, otherwise the error to store."""
    try:
        # httpx timeouts apply per phase, so the deadline for the whole request is enforced here.
        async with (
            asyncio.timeout(config.alert_timeout_ms / 1000),
            client.stream("POST", config.alert_webhook_url, json={"text": text}) as response,
        ):
            if 200 <= response.status_code < 300:
                return None
            return f"HTTP {response.status_code}"
    except (TimeoutError, httpx.TimeoutException):
        return "timeout"
    except Exception:
        return "network error"


async def run_worker(config: Config) -> None:
    path = config.database_path
    timeout = httpx.Timeout(config.alert_timeout_ms / 1000)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        while True:
            try:
                for row_id, event_id, text in await asyncio.to_thread(due_rows, path):
                    attempts = await asyncio.to_thread(claim, path, row_id, config.alert_timeout_ms)
                    if attempts is None:
                        continue
                    error = await post_alert(client, config, text)
                    if error is not None:
                        logger.warning("Alert for event %s failed: %s.", event_id, error)
                    await asyncio.to_thread(finish, path, row_id, attempts, error, config)
            except Exception as exc:
                logger.warning("The alert worker could not use the database: %s", exc)
            await asyncio.sleep(POLL_SECONDS)
