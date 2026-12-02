import hashlib
import hmac
import json
import re
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from .config import Config
from .db import connect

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
