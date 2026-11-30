import os
from dataclasses import dataclass
from pathlib import Path

MAX_BODY_BYTES = 1_048_576


def load_dotenv(path: Path = Path(".env")) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class Config:
    webhook_secret: str
    admin_token: str
    database_path: str
    retention_days: int
    port: int


def load_config() -> Config:
    load_dotenv()
    env = os.environ
    try:
        retention = max(0, int(env.get("RETENTION_DAYS") or "30"))
    except ValueError:
        retention = 30
    try:
        port = int(env.get("PORT") or "8000")
    except ValueError:
        port = 8000
    return Config(
        webhook_secret=env.get("SENT_DM_WEBHOOK_SECRET", ""),
        admin_token=env.get("ADMIN_TOKEN", ""),
        database_path=env.get("DATABASE_PATH") or "./data/events.db",
        retention_days=retention,
        port=port,
    )
