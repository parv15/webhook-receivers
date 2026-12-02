"""The last refused webhook deliveries, kept in memory only. Bodies, signatures and header values are never stored."""

import re
import time
from collections import deque
from typing import Any

from starlette.datastructures import Headers

from .db import now_iso

REFUSED_LIMIT = 50
CHECKS = {
    "secret_not_configured": "secret",
    "payload_too_large": "size",
    "missing_headers": "headers",
    "invalid_timestamp": "timestamp",
    "timestamp_out_of_range": "timestamp",
    "signature_mismatch": "signature",
    "invalid_payload": "payload",
    "processing_failed": "processing",
}
FRAMING_HEADERS = ("content-type", "content-encoding", "content-length", "transfer-encoding")
MAX_SKEW_TIMESTAMP = 1_000_000_000_000

refused: deque[dict[str, Any]] = deque(maxlen=REFUSED_LIMIT)


def skew_seconds(value: str | None) -> int | None:
    if value is None or not re.fullmatch(r"-?[0-9]+", value):
        return None
    try:
        sent = int(value)
    except ValueError:
        return None
    return None if abs(sent) > MAX_SKEW_TIMESTAMP else int(time.time()) - sent


def record(headers: Headers, status: int, code: str, body_bytes: int | None) -> None:
    version = 2 if "webhook-id" in headers else 1
    names = {name for name in headers if name.startswith(("webhook-", "x-webhook-")) or name in FRAMING_HEADERS}
    timestamp = headers.get("webhook-timestamp" if version == 2 else "x-webhook-timestamp")
    refused.append(
        {
            "at": now_iso(),
            "code": code,
            "status": status,
            "check": CHECKS[code],
            "version": version,
            "headers": sorted(names),
            "bodyBytes": body_bytes,
            "skewSeconds": skew_seconds(timestamp),
        }
    )
