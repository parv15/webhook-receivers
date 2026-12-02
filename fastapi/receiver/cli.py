import argparse
import os
import re
import sys
from pathlib import Path
from typing import NoReturn

import sent_dm

from .config import load_dotenv

DEFAULT_EVENTS = "message,contact,templates,channel"
TEST_EVENT_TYPE = "message.delivered"
ENV_FILE = Path(".env")
SECRET_NAME = "SENT_DM_WEBHOOK_SECRET"
SECRET_LINE = re.compile(rf"\s*(export\s+)?{SECRET_NAME}\s*=")
USAGE = "Usage: python -m receiver.cli register <https address> [--events a,b] or test."


def fail(message: str) -> NoReturn:
    print(message, file=sys.stderr)
    sys.exit(1)


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        fail(USAGE)


def make_client() -> sent_dm.Sent:
    api_key = os.environ.get("SENT_DM_API_KEY", "")
    if not api_key:
        fail("SENT_DM_API_KEY is not set. Add it to .env first.")
    return sent_dm.Sent(api_key=api_key)


def save_secret(secret: str) -> None:
    current = ENV_FILE.read_text(encoding="utf-8").rstrip("\n") if ENV_FILE.is_file() else ""
    lines = current.split("\n") if current else []
    entry = f"{SECRET_NAME}={secret}"
    found = any(SECRET_LINE.match(line) for line in lines)
    lines = [entry if SECRET_LINE.match(line) else line for line in lines]
    if not found:
        lines.append(entry)
    fd = os.open(ENV_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    os.chmod(ENV_FILE, 0o600)


def register(address: str, events: str) -> None:
    if not address.startswith("https://"):
        fail("The address must start with https://.")
    url = address.rstrip("/") + "/webhooks/sent"
    event_types = [item.strip() for item in events.split(",") if item.strip()]
    if not event_types:
        fail("--events needs at least one event type.")
    client = make_client()
    response = client.webhooks.create(display_name="Webhook receiver", endpoint_url=url, event_types=event_types)
    secret = response.data.signing_secret if response.data else None
    if not secret:
        fail("Sent did not return a signing secret.")
    try:
        save_secret(secret)
    except OSError as exc:
        fail(
            f"The webhook was created at {url}, but .env could not be written: {exc.strerror or exc}. "
            f"Rotate its signing secret in the Sent dashboard and set {SECRET_NAME} yourself."
        )
    print(f"Webhook registered: {url}")
    print(f"The signing secret was saved to .env as {SECRET_NAME}.")


def send_test() -> None:
    client = make_client()
    candidates = [hook for hook in client.webhooks.list() if hook.id]
    if not candidates:
        fail("No webhook is registered yet. Run the register command first.")
    latest = max(candidates, key=lambda hook: hook.created_at.timestamp() if hook.created_at else 0)
    assert latest.id is not None
    result = client.webhooks.test(latest.id, event_type=TEST_EVENT_TYPE)
    outcome = result.data
    if outcome is None:
        fail("Sent did not return a test result.")
    message = outcome.message or ""
    if outcome.success is not True:
        fail(f"The test delivery to {latest.endpoint_url} failed. {message}".strip())
    print(f"Test delivery sent to {latest.endpoint_url}. {message}".strip())


def describe(exc: sent_dm.APIStatusError) -> str:
    if exc.status_code in (401, 403):
        return "Sent rejected the API key. Check SENT_DM_API_KEY."
    body = exc.body
    error = body.get("error") if isinstance(body, dict) else None
    detail = error.get("message") if isinstance(error, dict) else None
    suffix = f": {detail}" if isinstance(detail, str) and detail else "."
    return f"Sent returned an error (status {exc.status_code}){suffix}"


def main() -> None:
    load_dotenv()
    parser = Parser(prog="python -m receiver.cli")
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
    except sent_dm.APIStatusError as exc:
        fail(describe(exc))
    except sent_dm.APIConnectionError:
        fail("Could not reach the Sent API.")


if __name__ == "__main__":
    main()
