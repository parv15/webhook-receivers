import asyncio
import contextlib
from datetime import UTC, datetime, timedelta

from .db import connect, format_time


def prune(database_path: str, days: int) -> None:
    if days <= 0:
        return
    cutoff = format_time(datetime.now(UTC) - timedelta(days=days))
    con = connect(database_path)
    try:
        con.execute("DELETE FROM events WHERE received_at < ?", (cutoff,))
    finally:
        con.close()


async def prune_every_hour(database_path: str, days: int) -> None:
    while True:
        await asyncio.sleep(3600)
        with contextlib.suppress(Exception):
            await asyncio.to_thread(prune, database_path, days)
