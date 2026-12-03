"""Event handlers. Add your own logic in apply_event; it runs inside the delivery transaction."""

import sqlite3
from typing import Any

from .config import PSEUDO_CHANNELS
from .db import parse_time
from .outbox import enqueue

RANKS = {
    "QUEUED": 1,
    "SCHEDULED": 1,
    "ROUTED": 2,
    "SENT": 3,
    "FAILED": 4,
    "FILTERED": 4,
    "BLOCKED": 4,
    "CANCELLED": 4,
    "DELIVERED": 5,
    "READ": 6,
}
COMPLIANCE_KEYWORDS = {"stop", "cancel", "unsubscribe", "quit", "end", "start", "unstop", "subscribe", "help", "info"}
MESSAGE_ALERTS = {"message.failed": "failed", "message.blocked": "blocked", "message.filtered": "filtered"}
OPT_EVENTS = ("contact.opt_out", "contact.opt_in")


def rank(status: str) -> int:
    return RANKS.get(status, 1)


def text_or_none(value: object) -> str | None:
    return value if isinstance(value, str) else None


def keep_old(new: str | None, old: str | None) -> str | None:
    return old if new is None else new


def is_keyword(text: str | None) -> bool:
    return text is not None and text.strip().lower() in COMPLIANCE_KEYWORDS


def apply_event(
    con: sqlite3.Connection,
    event_id: str,
    field: str,
    event: str | None,
    payload: dict[str, Any],
    event_at: str,
    received_at: str,
    alerts: bool,
) -> None:
    alert: tuple[str, str | None] | None = None
    if field == "message" and event == "message.received":
        if store_reply(con, payload, event_at) and not is_keyword(text_or_none(payload.get("text"))):
            alert = ("reply", text_or_none(payload.get("message_id")))
    elif field == "message":
        if project_message(con, payload, event_at, received_at) and event in MESSAGE_ALERTS:
            alert = (MESSAGE_ALERTS[event], text_or_none(payload.get("message_id")))
    elif field == "contact" and event in OPT_EVENTS and store_opt_out(con, payload, event_at):
        alert = ("opt_out", None)
    # Add your own logic here. It runs inside the delivery transaction, before the alert row is written.
    if alerts and alert:
        enqueue(con, event_id, alert[0], alert[1], payload, received_at)


def project_message(con: sqlite3.Connection, payload: dict[str, Any], event_at: str, received_at: str) -> bool:
    message_id = payload.get("message_id")
    raw_status = payload.get("message_status")
    if not isinstance(message_id, str) or not isinstance(raw_status, str):
        return False
    status = raw_status.upper()
    new_channel = text_or_none(payload.get("channel"))
    if new_channel is not None and new_channel.lower() in PSEUDO_CHANNELS:
        new_channel = None
    current = con.execute("SELECT * FROM messages WHERE message_id = ?", (message_id,)).fetchone()
    if current is None:
        con.execute(
            "INSERT INTO messages (message_id, status, channel, template_name, reason_code, reason, scheduled_at,"
            " last_event_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                message_id,
                status,
                new_channel,
                text_or_none(payload.get("template_name")),
                text_or_none(payload.get("reason_code")),
                text_or_none(payload.get("reason")),
                text_or_none(payload.get("scheduled_at")),
                event_at,
                received_at,
            ),
        )
        return True
    old_rank = rank(current["status"])
    new_rank = rank(status)
    if current["status"] in ("DELIVERED", "READ") and not (status == "READ" and new_rank > old_rank):
        return False
    if event_at < current["last_event_at"]:
        return False
    if event_at == current["last_event_at"] and new_rank < old_rank:
        return False
    con.execute(
        "UPDATE messages SET status = ?, channel = ?, template_name = ?, reason_code = ?, reason = ?,"
        " scheduled_at = ?, last_event_at = ?, updated_at = ? WHERE message_id = ?",
        (
            status,
            keep_old(new_channel, current["channel"]),
            keep_old(text_or_none(payload.get("template_name")), current["template_name"]),
            text_or_none(payload.get("reason_code")),
            text_or_none(payload.get("reason")),
            keep_old(text_or_none(payload.get("scheduled_at")), current["scheduled_at"]),
            event_at,
            received_at,
            message_id,
        ),
    )
    return True


def store_reply(con: sqlite3.Connection, payload: dict[str, Any], event_at: str) -> bool:
    message_id = payload.get("message_id")
    sender = payload.get("inbound_number")
    if not isinstance(message_id, str) or not isinstance(sender, str):
        return False
    text = text_or_none(payload.get("text"))
    cursor = con.execute(
        "INSERT OR IGNORE INTO replies (message_id, from_number, to_number, text, channel, compliance_keyword,"
        " received_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            message_id,
            sender,
            text_or_none(payload.get("outbound_number")),
            text,
            text_or_none(payload.get("channel")),
            1 if is_keyword(text) else 0,
            parse_time(payload.get("received_at")) or event_at,
        ),
    )
    return cursor.rowcount == 1


def store_opt_out(con: sqlite3.Connection, payload: dict[str, Any], event_at: str) -> bool:
    phone = payload.get("from")
    opted_out = payload.get("opt_out")
    if not isinstance(phone, str) or not isinstance(opted_out, bool):
        return False
    cursor = con.execute(
        "INSERT INTO opt_outs (phone, opted_out, source, event_at) VALUES (?, ?, ?, ?)"
        " ON CONFLICT(phone) DO UPDATE SET opted_out = excluded.opted_out, source = excluded.source,"
        " event_at = excluded.event_at WHERE excluded.event_at >= opt_outs.event_at",
        (phone, 1 if opted_out else 0, text_or_none(payload.get("source")), event_at),
    )
    return cursor.rowcount == 1
