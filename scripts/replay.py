"""Posts a stored event to a receiver again, signed with a fresh timestamp.

Example:
    python scripts/replay.py --db fastapi/data/webhooks.db --event-id ID --url http://localhost:8000/webhooks/sent --secret whsec_...
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time
import uuid
from pathlib import Path
from typing import List, Optional

import sentsim


def stored_body(db: str, event_id: str) -> bytes:
    path = Path(db)
    if not path.is_file():
        raise sentsim.SimError(f"The database file {db} does not exist.")
    try:
        con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
        try:
            row = con.execute("SELECT body FROM events WHERE id = ?", (event_id,)).fetchone()
        finally:
            con.close()
    except sqlite3.Error as error:
        raise sentsim.SimError(f"Could not read the events table of {db}: {error}.", 1) from None
    if row is None:
        raise sentsim.SimError(f"The database {db} has no event with the id {event_id}.")
    return row[0] if isinstance(row[0], bytes) else row[0].encode("utf-8")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="replay.py",
        description="Read the stored body of one event and post it again with a fresh timestamp and signature. "
        "By default the stored event id is the webhook id, so the receiver answers duplicate.",
    )
    parser.add_argument("--db", required=True, help="path of the receiver SQLite file, opened read only")
    parser.add_argument("--event-id", required=True, help="id of the stored event")
    parser.add_argument("--url", required=True, help="webhook address of the receiver")
    parser.add_argument("--secret", required=True, help="signing secret of the receiver, the whsec_ value")
    parser.add_argument("--legacy", action="store_true", help="sign with the X-Webhook-* headers")
    parser.add_argument("--new-id", action="store_true", help="send a fresh webhook id so the event is processed again")
    args = parser.parse_args(argv)
    sentsim.check_url(args.url)
    key = sentsim.decode_secret(args.secret)
    body = stored_body(args.db, args.event_id)
    webhook_id = str(uuid.uuid4()) if args.new_id else args.event_id
    headers = sentsim.signed_headers(key, webhook_id, int(time.time()), body, args.legacy, str(uuid.uuid4()))
    status, text = sentsim.post(args.url, headers, body)
    print(f"replay -> {status} {sentsim.short(text)}", flush=True)
    return 0 if 200 <= status < 300 else 1


if __name__ == "__main__":
    sentsim.execute(main)
