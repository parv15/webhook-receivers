import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  id TEXT NOT NULL UNIQUE,
  field TEXT NOT NULL,
  event TEXT,
  message_id TEXT,
  event_timestamp TEXT NOT NULL,
  received_at TEXT NOT NULL,
  signature_version INTEGER NOT NULL,
  body TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_received_at ON events (received_at);
CREATE INDEX IF NOT EXISTS events_message_id ON events (message_id);
CREATE TABLE IF NOT EXISTS messages (
  message_id TEXT PRIMARY KEY,
  status TEXT NOT NULL,
  channel TEXT,
  template_name TEXT,
  reason_code TEXT,
  reason TEXT,
  scheduled_at TEXT,
  last_event_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS replies (
  message_id TEXT PRIMARY KEY,
  from_number TEXT NOT NULL,
  to_number TEXT,
  text TEXT,
  channel TEXT,
  compliance_keyword INTEGER NOT NULL,
  received_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS opt_outs (
  phone TEXT PRIMARY KEY,
  opted_out INTEGER NOT NULL,
  source TEXT,
  event_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL,
  message_id TEXT,
  text TEXT NOT NULL,
  created_at TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,
  next_attempt_at TEXT NOT NULL,
  sent_at TEXT,
  failed_at TEXT,
  last_error TEXT
);
CREATE INDEX IF NOT EXISTS outbox_due ON outbox (sent_at, failed_at, next_attempt_at);
CREATE TABLE IF NOT EXISTS resolved (
  item_id TEXT PRIMARY KEY,
  resolved_at TEXT NOT NULL
);
"""


def connect(path: str) -> sqlite3.Connection:
    con = sqlite3.connect(path, isolation_level=None, timeout=5.0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout = 5000")
    return con


def init_db(path: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = connect(path)
    try:
        con.execute("PRAGMA journal_mode = WAL")
        con.executescript(SCHEMA)
    finally:
        con.close()


def format_time(moment: datetime) -> str:
    utc = moment.astimezone(UTC)
    return f"{utc.year:04d}" + utc.strftime("-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"


def now_iso() -> str:
    return format_time(datetime.now(UTC))


RFC3339 = re.compile(
    r"\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])T([01]\d|2[0-3]):[0-5]\d:[0-5]\d(\.\d+)?"
    r"(Z|[+-]([01]\d|2[0-3]):[0-5]\d)",
    re.ASCII,
)


def parse_time(value: object) -> str | None:
    if not isinstance(value, str) or not RFC3339.fullmatch(value):
        return None
    try:
        return format_time(datetime.fromisoformat(value))
    except (ValueError, OverflowError):
        return None
