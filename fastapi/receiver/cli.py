import argparse
import os
import sys
from pathlib import Path

import sent_dm

from .config import load_dotenv

DEFAULT_EVENTS = "message,contact,templates,channel"
TEST_EVENT_TYPE = "message.delivered"
ENV_FILE = Path(".env")


def fail(message: str) -> None:
    print(message)
    sys.exit(1)


def make_client() -> sent_dm.Sent:
    api_key = os.environ.get("SENT_DM_API_KEY", "")
    if not api_key:
        fail("SENT_DM_API_KEY is not set. Add it to .env first.")
    return sent_dm.Sent(api_key=api_key)


def save_secret(secret: str) -> None:
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines() if ENV_FILE.is_file() else []
    entry = f"SENT_DM_WEBHOOK_SECRET={secret}"
    for index, line in enumerate(lines):
        if line.strip().removeprefix("export ").strip().startswith("SENT_DM_WEBHOOK_SECRET="):
            lines[index] = entry
            break
    else:
        lines.append(entry)
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def register(address: str, events: str) -> None:
    if not address.startswith("https://"):
        fail("The address must start with https://.")
    url = address.rstrip("/") + "/webhooks/sent"
    event_types = [item.strip() for item in events.split(",") if item.strip()]
    client = make_client()
    response = client.webhooks.create(display_name="Webhook receiver", endpoint_url=url, event_types=event_types)
    secret = response.data.signing_secret if response.data else None
    if not secret:
        fail("Sent did not return a signing secret.")
    save_secret(secret or "")
    print(f"Webhook registered: {url}")
    print("The signing secret was saved to .env as SENT_DM_WEBHOOK_SECRET.")


def send_test() -> None:
    client = make_client()
    listing = client.webhooks.list()
    webhooks = listing.data.webhooks if listing.data and listing.data.webhooks else []
    candidates = [hook for hook in webhooks if hook.id]
    if not candidates:
        fail("No webhook is registered yet. Run the register command first.")
    latest = max(candidates, key=lambda hook: hook.created_at.timestamp() if hook.created_at else 0)
    assert latest.id is not None
    result = client.webhooks.test(latest.id, event_type=TEST_EVENT_TYPE)
    outcome = result.data
    message = (outcome.message if outcome else None) or ""
    if outcome is None or outcome.success is False:
        fail(f"Sent could not deliver the test event. {message}".strip())
    print(f"Test delivery sent to {latest.endpoint_url}. {message}".strip())


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(prog="python -m receiver.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    register_parser = commands.add_parser("register", help="Register this receiver with Sent.")
    register_parser.add_argument("address")
    register_parser.add_argument("--events", default=DEFAULT_EVENTS)
    commands.add_parser("test", help="Ask Sent to send a test delivery.")
    args = parser.parse_args()
    try:
        if args.command == "register":
            register(args.address, args.events)
        else:
            send_test()
    except sent_dm.APIError as exc:
        fail(f"Sent returned an error: {exc.message}")
    except sent_dm.APIConnectionError:
        fail("Could not reach the Sent API.")


if __name__ == "__main__":
    main()
