"""Fills a receiver with a believable day for Maple Street Dental, so the dashboard has something to show.

Example:
    python scripts/seed_demo.py --url http://localhost:8000/webhooks/sent --secret whsec_...

The ids are fixed, so running it a second time is answered as duplicates and stores nothing new.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from typing import List, Optional

import sentsim

HOUR = 3600


def older_events(ids: sentsim.Ids) -> List[sentsim.Delivery]:
    """Events from earlier in the day, placed before the morning of reminders."""
    grace = sentsim.Patient("Grace", "Liu", "+14155550110", "8:00 AM")
    alan = sentsim.Patient("Alan", "Brooks", "+14155550111", "8:45 AM")
    helen = sentsim.Patient("Helen", "Ward", "+14155550112", "9:00 AM")
    omar = sentsim.Patient("Omar", "Haddad", "+14155550113", "10:30 AM")
    deliveries: List[sentsim.Delivery] = []
    deliveries += sentsim.Flow(ids, grace, -4 * HOUR, prefix=True).queued().routed("sms").failed("sms", "DELIVERY_003", sentsim.NO_SENDER).deliveries
    free_text = sentsim.Flow(ids, alan, -3 * HOUR, prefix=True)
    free_text.reply("Do I need to bring my insurance card?", gap=0)
    deliveries += free_text.deliveries
    deliveries += sentsim.Flow(ids, helen, -2 * HOUR, prefix=True).stop(gap=0).deliveries
    deliveries += sentsim.Flow(ids, omar, -HOUR, prefix=True).queued().status("BLOCKED", code="BUSINESS_003", reason=sentsim.LOW_BALANCE).deliveries
    return deliveries


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="seed_demo.py",
        description="Run the dental-reminder scenario through a real receiver and add a few older events, "
        "so the dashboard shows a failed reminder, a free text reply, a STOP and a blocked message.",
    )
    parser.add_argument("--url", required=True, help="webhook address of the receiver, for example http://localhost:8000/webhooks/sent")
    parser.add_argument("--secret", required=True, help="signing secret of the receiver, the whsec_ value")
    parser.add_argument("--legacy", action="store_true", help="sign with the X-Webhook-* headers")
    args = parser.parse_args(argv)
    sentsim.check_url(args.url)
    key = sentsim.decode_secret(args.secret)
    ids = sentsim.Ids("demo")
    deliveries = older_events(ids) + sentsim.dental_reminder(ids)
    deliveries = [replace(d, expect=("processed", "duplicate")) for d in sorted(deliveries, key=lambda d: d.offset)]
    unexpected = sentsim.run(args.url, key, deliveries, args.legacy)
    if unexpected:
        print(f"Error: {unexpected} of {len(deliveries)} answers were not accepted.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sentsim.execute(main)
