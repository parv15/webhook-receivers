import hashlib
import hmac
import json
import re
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from . import refused
from .config import Config
from .db import connect, now_iso

router = APIRouter(prefix="/api")


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def digest(value: str) -> bytes:
    return hashlib.sha256(value.encode()).digest()


def require_admin(request: Request) -> None:
    config: Config = request.app.state.config
    if not config.admin_token:
        raise ApiError(403, "admin_disabled", "The admin API is disabled because ADMIN_TOKEN is not set.")
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(digest(token), digest(config.admin_token)):
        raise ApiError(401, "unauthorized", "A valid bearer token is required.")


def param(request: Request, name: str) -> str | None:
    values = request.query_params.getlist(name)
    if len(values) > 1:
        raise ApiError(400, "invalid_query", f"{name} may be given only once.")
    return values[0] if values else None


def parse_int(value: str | None, default: int | None, low: int, high: int) -> int | None:
    if value is None:
        return default
    digits = value.lstrip("0")
    if not re.fullmatch(r"[0-9]+", value) or len(digits) > 19 or not low <= int(digits or "0") <= high:
        raise ApiError(400, "invalid_query", "A query parameter is not valid.")
    return int(digits or "0")


def limit_of(request: Request) -> int:
    value = parse_int(param(request, "limit"), 50, 1, 200)
    assert value is not None
    return value


def event_json(row: sqlite3.Row) -> dict[str, Any]:
    try:
        payload = json.loads(row["body"]).get("payload")
    except (ValueError, AttributeError):
        payload = None
    return {
        "seq": row["seq"],
        "id": row["id"],
        "field": row["field"],
        "event": row["event"],
        "messageId": row["message_id"],
        "timestamp": row["event_timestamp"],
        "receivedAt": row["received_at"],
        "signatureVersion": row["signature_version"],
        "payload": payload if isinstance(payload, dict) else {},
    }


def message_json(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "messageId": row["message_id"],
        "status": row["status"],
        "channel": row["channel"],
        "templateName": row["template_name"],
        "reasonCode": row["reason_code"],
        "reason": row["reason"],
        "scheduledAt": row["scheduled_at"],
        "lastEventAt": row["last_event_at"],
        "updatedAt": row["updated_at"],
    }


def query(path: str, sql: str, args: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
    con = connect(path)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


@router.api_route("/events", methods=["GET", "HEAD"], dependencies=[Depends(require_admin)])
async def list_events(request: Request) -> dict[str, Any]:
    limit = limit_of(request)
    before = parse_int(param(request, "before"), None, 0, 2**63 - 1)
    conditions: list[str] = []
    args: list[Any] = []
    if before is not None:
        conditions.append("seq < ?")
        args.append(before)
    field = param(request, "field")
    if field:
        conditions.append("field = ?")
        args.append(field)
    message_id = param(request, "messageId")
    if message_id:
        conditions.append("message_id = ?")
        args.append(message_id)
    where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    rows = await run_in_threadpool(
        query,
        request.app.state.config.database_path,
        f"SELECT * FROM events{where} ORDER BY seq DESC LIMIT ?",
        (*args, limit),
    )
    events = [event_json(row) for row in rows]
    return {"events": events, "nextBefore": events[-1]["seq"] if len(events) == limit else None}


@router.api_route("/messages", methods=["GET", "HEAD"], dependencies=[Depends(require_admin)])
async def list_messages(request: Request) -> dict[str, Any]:
    rows = await run_in_threadpool(
        query,
        request.app.state.config.database_path,
        "SELECT * FROM messages ORDER BY updated_at DESC, message_id LIMIT ?",
        (limit_of(request),),
    )
    return {"messages": [message_json(row) for row in rows]}


@router.api_route("/messages/{message_id}", methods=["GET", "HEAD"], dependencies=[Depends(require_admin)])
async def get_message(message_id: str, request: Request) -> dict[str, Any]:
    path = request.app.state.config.database_path
    found = await run_in_threadpool(query, path, "SELECT * FROM messages WHERE message_id = ?", (message_id,))
    if not found:
        raise HTTPException(404)
    events = await run_in_threadpool(
        query, path, "SELECT * FROM events WHERE message_id = ? ORDER BY seq", (message_id,)
    )
    return {"message": message_json(found[0]), "events": [event_json(row) for row in events]}


@router.api_route("/replies", methods=["GET", "HEAD"], dependencies=[Depends(require_admin)])
async def list_replies(request: Request) -> dict[str, Any]:
    rows = await run_in_threadpool(
        query,
        request.app.state.config.database_path,
        "SELECT * FROM replies ORDER BY received_at DESC, message_id LIMIT ?",
        (limit_of(request),),
    )
    return {
        "replies": [
            {
                "messageId": row["message_id"],
                "from": row["from_number"],
                "to": row["to_number"],
                "text": row["text"],
                "channel": row["channel"],
                "complianceKeyword": bool(row["compliance_keyword"]),
                "receivedAt": row["received_at"],
            }
            for row in rows
        ]
    }


@router.api_route("/opt-outs", methods=["GET", "HEAD"], dependencies=[Depends(require_admin)])
async def list_opt_outs(request: Request) -> dict[str, Any]:
    rows = await run_in_threadpool(
        query,
        request.app.state.config.database_path,
        "SELECT * FROM opt_outs ORDER BY event_at DESC, phone LIMIT ?",
        (limit_of(request),),
    )
    return {
        "optOuts": [
            {
                "phone": row["phone"],
                "optedOut": bool(row["opted_out"]),
                "source": row["source"],
                "eventAt": row["event_at"],
            }
            for row in rows
        ]
    }


def count_all(path: str) -> dict[str, Any]:
    con = connect(path)
    try:
        by_field = {
            row["field"]: row["n"] for row in con.execute("SELECT field, COUNT(*) AS n FROM events GROUP BY field")
        }

        def count(table: str) -> int:
            return int(con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])

        return {
            "events": sum(by_field.values()),
            "messages": count("messages"),
            "replies": count("replies"),
            "optOuts": count("opt_outs"),
            "byField": by_field,
        }
    finally:
        con.close()


@router.api_route("/stats", methods=["GET", "HEAD"], dependencies=[Depends(require_admin)])
async def stats(request: Request) -> dict[str, Any]:
    return await run_in_threadpool(count_all, request.app.state.config.database_path)


OPEN_MESSAGES = (
    "FROM messages m WHERE m.status IN ('FAILED', 'BLOCKED', 'FILTERED') AND NOT EXISTS"
    " (SELECT 1 FROM resolved r WHERE r.item_id = 'message:' || m.message_id AND r.resolved_at >= m.updated_at)"
)
OPEN_REPLIES = (
    "FROM replies p WHERE p.compliance_keyword = 0 AND NOT EXISTS"
    " (SELECT 1 FROM resolved r WHERE r.item_id = 'reply:' || p.message_id)"
)
CANDIDATES = {
    "message": "SELECT 1 FROM messages WHERE message_id = ? AND status IN ('FAILED', 'BLOCKED', 'FILTERED')",
    "reply": "SELECT 1 FROM replies WHERE message_id = ? AND compliance_keyword = 0",
}


def newest_phone(con: sqlite3.Connection, message_id: str) -> str | None:
    for row in con.execute("SELECT body FROM events WHERE message_id = ? ORDER BY seq DESC", (message_id,)):
        try:
            payload = json.loads(row["body"]).get("payload")
        except (ValueError, AttributeError):
            continue
        phone = payload.get("outbound_number") if isinstance(payload, dict) else None
        if isinstance(phone, str):
            return phone
    return None


def message_item(row: sqlite3.Row, phone: str | None) -> dict[str, Any]:
    return {
        "id": f"message:{row['message_id']}",
        "kind": "message",
        "messageId": row["message_id"],
        "status": row["status"],
        "channel": row["channel"],
        "reasonCode": row["reason_code"],
        "reason": row["reason"],
        "phone": phone,
        "text": None,
        "at": row["updated_at"],
    }


def reply_item(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": f"reply:{row['message_id']}",
        "kind": "reply",
        "messageId": row["message_id"],
        "status": None,
        "channel": row["channel"],
        "reasonCode": None,
        "reason": None,
        "phone": row["from_number"],
        "text": row["text"],
        "at": row["received_at"],
    }


def read_attention(path: str, limit: int, enabled: bool) -> dict[str, Any]:
    con = connect(path)
    try:
        con.execute("BEGIN")
        messages = con.execute(
            f"SELECT m.* {OPEN_MESSAGES} ORDER BY m.updated_at DESC, m.message_id LIMIT ?", (limit,)
        ).fetchall()
        replies = con.execute(
            f"SELECT p.* {OPEN_REPLIES} ORDER BY p.received_at DESC, p.message_id LIMIT ?", (limit,)
        ).fetchall()
        items = [message_item(row, newest_phone(con, row["message_id"])) for row in messages]
        items += [reply_item(row) for row in replies]
        items.sort(key=lambda item: item["id"])
        items.sort(key=lambda item: item["at"], reverse=True)
        total = con.execute(f"SELECT COUNT(*) {OPEN_MESSAGES}").fetchone()[0]
        total += con.execute(f"SELECT COUNT(*) {OPEN_REPLIES}").fetchone()[0]
        pending, sent, failed = con.execute(
            "SELECT COALESCE(SUM(sent_at IS NULL AND failed_at IS NULL), 0), COALESCE(SUM(sent_at IS NOT NULL), 0),"
            " COALESCE(SUM(failed_at IS NOT NULL), 0) FROM outbox"
        ).fetchone()
        last = con.execute(
            "SELECT last_error FROM outbox WHERE last_error IS NOT NULL AND sent_at IS NULL ORDER BY id DESC LIMIT 1"
        ).fetchone()
        outbox = {
            "enabled": enabled,
            "pending": pending,
            "sent": sent,
            "failed": failed,
            "lastError": last[0] if last else None,
        }
        return {"items": items[:limit], "total": total, "outbox": outbox}
    finally:
        con.close()


def resolve_item(path: str, item_id: str) -> str | None:
    kind, _, key = item_id.partition(":")
    if kind not in CANDIDATES:
        return None
    con = connect(path)
    try:
        con.execute("BEGIN IMMEDIATE")
        if con.execute(CANDIDATES[kind], (key,)).fetchone() is None:
            return None
        resolved_at = now_iso()
        con.execute(
            "INSERT INTO resolved (item_id, resolved_at) VALUES (?, ?)"
            " ON CONFLICT(item_id) DO UPDATE SET resolved_at = excluded.resolved_at",
            (item_id, resolved_at),
        )
        con.execute("COMMIT")
        return resolved_at
    finally:
        con.close()


@router.api_route("/attention", methods=["GET", "HEAD"], dependencies=[Depends(require_admin)])
async def attention(request: Request) -> dict[str, Any]:
    config: Config = request.app.state.config
    return await run_in_threadpool(
        read_attention, config.database_path, limit_of(request), bool(config.alert_webhook_url)
    )


@router.api_route("/attention/{item_id}/resolve", methods=["POST"], dependencies=[Depends(require_admin)])
async def resolve_attention(item_id: str, request: Request) -> dict[str, str]:
    resolved_at = await run_in_threadpool(resolve_item, request.app.state.config.database_path, item_id)
    if resolved_at is None:
        raise HTTPException(404)
    return {"id": item_id, "resolvedAt": resolved_at}


@router.api_route("/refused", methods=["GET", "HEAD"], dependencies=[Depends(require_admin)])
async def list_refused() -> dict[str, Any]:
    return {"refused": list(reversed(refused.refused))}
