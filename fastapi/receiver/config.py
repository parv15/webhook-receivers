import os
import re
from dataclasses import dataclass
from pathlib import Path

MAX_BODY_BYTES = 1_048_576
MAX_NESTING = 64
QUOTES = "'\"`"


def parse_line(raw: str) -> tuple[str, str] | None:
    line = raw.strip().removeprefix("export ")
    if not line or line.startswith("#"):
        return None
    key, separator, value = line.partition("=")
    key = key.strip()
    if not separator or not key:
        return None
    value = value.strip()
    if value and value[0] in QUOTES and (end := value.find(value[0], 1)) > 0:
        return key, value[1:end]
    return key, value.partition("#")[0].strip()


def load_dotenv(path: Path = Path(".env")) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        entry = parse_line(raw)
        if entry and entry[0] not in os.environ:
            os.environ[entry[0]] = entry[1]


@dataclass(frozen=True)
class Config:
    webhook_secret: str
    admin_token: str
    database_path: str
    retention_days: int
    port: int


def whole_number(name: str, value: str | None, default: int, low: int, high: int) -> int:
    text = (value or "").strip()
    if not text:
        return default
    if not re.fullmatch(r"[0-9]{1,9}", text) or not low <= int(text) <= high:
        raise SystemExit(f"{name} must be a whole number from {low} to {high}.")
    return int(text)


def load_config() -> Config:
    load_dotenv()
    env = os.environ
    return Config(
        webhook_secret=env.get("SENT_DM_WEBHOOK_SECRET", ""),
        admin_token=env.get("ADMIN_TOKEN", ""),
        database_path=env.get("DATABASE_PATH") or "./data/events.db",
        retention_days=whole_number("RETENTION_DAYS", env.get("RETENTION_DAYS"), 30, 0, 36500),
        port=whole_number("PORT", env.get("PORT"), 8000, 1, 65535),
    )
