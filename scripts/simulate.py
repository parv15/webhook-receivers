"""Posts signed Sent webhook events to a receiver so you can watch it work without sending a real message.

Example:
    python scripts/simulate.py --url http://localhost:8000/webhooks/sent --secret whsec_... --scenario reroute
"""

from __future__ import annotations

import argparse
import sys
from typing import List, Optional

import sentsim


def non_negative(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        value = -1.0
    if not value >= 0:
        raise argparse.ArgumentTypeError("the delay must be a number of seconds, zero or more.")
    return value


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        prog="simulate.py",
        description="Post signed Sent webhook events for a Maple Street Dental scenario to a receiver. "
        "The exit code is 0 when every answer is the one the scenario expects and 1 otherwise.",
    )
    result.add_argument("--url", help="webhook address of the receiver, for example http://localhost:8000/webhooks/sent")
    result.add_argument("--secret", help="signing secret of the receiver, the whsec_ value")
    result.add_argument("--scenario", help="scenario to run, see --list")
    result.add_argument("--legacy", action="store_true", help="sign with the X-Webhook-* headers instead of the webhook-* headers")
    result.add_argument("--phone", default="+14155550100", help="patient phone number in E.164 form (default +14155550100)")
    result.add_argument("--delay", type=non_negative, default=0.0, help="seconds to wait between deliveries (default 0)")
    result.add_argument("--list", action="store_true", help="print the scenarios and exit")
    return result


def main(argv: Optional[List[str]] = None) -> int:
    args = parser().parse_args(argv)
    if args.list:
        width = max(len(name) for name in sentsim.SCENARIOS)
        for name, scenario in sentsim.SCENARIOS.items():
            print(f"{name.ljust(width)}  {scenario.description}")
        return 0
    if not (args.url and args.secret and args.scenario):
        parser().error("--url, --secret and --scenario are required unless --list is used.")
    if args.scenario not in sentsim.SCENARIOS:
        raise sentsim.SimError(f'Unknown scenario "{args.scenario}". Run with --list to see the names.')
    sentsim.check_url(args.url)
    key = sentsim.decode_secret(args.secret)
    patient = sentsim.Patient("Emily", "Carter", sentsim.check_phone(args.phone))
    deliveries = sentsim.SCENARIOS[args.scenario].build(sentsim.Ids(), patient)
    unexpected = sentsim.run(args.url, key, deliveries, args.legacy, args.delay)
    if unexpected:
        print(f"Error: {unexpected} of {len(deliveries)} answers were not the ones the scenario expects.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sentsim.execute(main)
