import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from conftest import deliver, envelope, iso


class AlertSink:
    """A local stand-in for a Slack incoming webhook. Each request takes the next planned answer."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.plan: list[tuple[int, float]] = []
        self.default = (200, 0.0)
        self.release = threading.Event()
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length)
                with outer.lock:
                    status, delay = outer.plan.pop(0) if outer.plan else outer.default
                    try:
                        body = json.loads(raw)
                    except ValueError:
                        body = None
                    outer.requests.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body, "raw": raw, "at": time.monotonic()})
                if delay == float("inf"):
                    outer.release.wait(30)
                elif delay:
                    time.sleep(delay)
                try:
                    self.send_response(status)
                    if status in (301, 302, 307, 308):
                        self.send_header("Location", "/elsewhere")
                    self.send_header("Content-Length", "2")
                    self.end_headers()
                    self.wfile.write(b"ok")
                except OSError:
                    pass

            do_GET = do_PUT = do_POST

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/services/T0MAPLE/B0DENTAL/not-a-real-token"

    def start(self) -> "AlertSink":
        self.thread.start()
        return self

    def stop(self) -> None:
        self.release.set()
        self.server.shutdown()
        self.server.server_close()

    def texts(self) -> list[str]:
        return [r["body"]["text"] for r in self.requests if r["body"] and r["path"].startswith("/services/")]

    def wait_for(self, count: int, timeout: float = 15.0) -> bool:
        return wait_until(lambda: len(self.requests) >= count, timeout)


def wait_until(predicate, timeout: float = 15.0, interval: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


def mid() -> str:
    return str(uuid.uuid4())


def reply_event(text, **extra) -> dict:
    payload = {"message_id": mid(), "updated_at": iso(), "account_id": "a", "inbound_number": "+14155550148", "outbound_number": "+14155550100", "text": text, "channel": "sms", "received_at": iso()}
    payload.update(extra)
    return envelope("message", "message.received", payload)


def opt_event(phone, flag, offset: int = 10, event: str = "contact.opt_out", **extra) -> dict:
    payload = {"account_id": "a", "contact_id": "c", "from": phone, "to": "+14155550100", "opt_out": flag, "source": "INBOUND_KEYWORD", "channel": "sms", "text": "STOP", "message_id": mid()}
    payload.update(extra)
    return envelope("contact", event, payload, iso(offset))


def post_all(server, documents) -> list:
    return [deliver(server, document) for document in documents]
