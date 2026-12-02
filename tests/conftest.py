import base64
import hashlib
import hmac
import http.client
import json
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

ROOT = Path(os.environ.get("RECEIVERS_ROOT", Path(__file__).resolve().parents[1]))
SECRET_BYTES = b"maple-street-goods-test-secret-32"
SECRET = "whsec_" + base64.b64encode(SECRET_BYTES).decode()
OTHER_SECRET = "whsec_" + base64.b64encode(b"some-other-secret-value-for-tests").decode()
ADMIN = "admin-token-for-tests"
STACKS = [s for s in ["express", "fastapi", "gin"] if (ROOT / s).is_dir() and (not os.environ.get("STACK") or os.environ["STACK"] == s)]


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


_express_built = False


def express_entry(name: str) -> str:
    """Runs the compiled output, as the Dockerfile does, so signals reach the app and not a wrapper."""
    global _express_built
    folder = ROOT / "express"
    if not _express_built:
        subprocess.run([str(folder / "node_modules/.bin/tsc"), "-p", "tsconfig.build.json"], cwd=folder, check=True)
        _express_built = True
    return str(folder / "dist" / name)


def build_command(stack: str, port: int, workdir: Path, module: bool = False) -> list[str]:
    folder = ROOT / stack
    if stack == "express":
        return ["node", express_entry("server.js")]
    if stack == "fastapi":
        python = str(folder / ".venv/bin/python")
        if module:
            return [python, "-m", "receiver"]
        return [str(folder / ".venv/bin/uvicorn"), "receiver.main:app", "--app-dir", str(folder), "--host", "127.0.0.1", "--port", str(port)]
    binary = workdir / "gin-receiver"
    if not binary.exists():
        subprocess.run(["go", "build", "-o", str(binary), "./cmd/receiver"], cwd=folder, check=True)
    return [str(binary)]


def build_cli(stack: str, workdir: Path) -> list[str]:
    folder = ROOT / stack
    if stack == "express":
        return ["node", express_entry("cli.js")]
    if stack == "fastapi":
        return [str(folder / ".venv/bin/python"), "-m", "receiver.cli"]
    binary = workdir / "gin-cli"
    if not binary.exists():
        subprocess.run(["go", "build", "-o", str(binary), "./cmd/cli"], cwd=folder, check=True)
    return [str(binary)]


@dataclass
class Server:
    stack: str
    url: str
    db: Path
    proc: subprocess.Popen
    log: Path
    cwd: Path
    client: httpx.Client = field(default=None)

    def stop(self, sig: int = signal.SIGTERM) -> None:
        self.client.close()
        if self.proc.poll() is None:
            self.proc.send_signal(sig)
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()

    def output(self) -> str:
        return self.log.read_text(errors="replace")

    def sql(self, query: str, args: tuple = ()) -> list[tuple]:
        con = sqlite3.connect(self.db, timeout=10)
        try:
            rows = con.execute(query, args).fetchall()
            con.commit()
            return rows
        finally:
            con.close()


def launch(stack: str, workdir: Path, db: Path | None = None, *, cwd: Path | None = None, module: bool = False, **env: str | None) -> tuple[subprocess.Popen, int, Path, Path, Path]:
    port = free_port()
    db = db or workdir / f"{uuid.uuid4().hex}.db"
    cwd = cwd or Path(tempfile.mkdtemp(prefix="cwd-", dir=workdir))
    full = {**os.environ, "PORT": str(port), "DATABASE_PATH": str(db), "SENT_DM_API_KEY": "", "RETENTION_DAYS": "30"}
    full.update({"SENT_DM_WEBHOOK_SECRET": SECRET, "ADMIN_TOKEN": ADMIN})
    if stack == "fastapi":
        full["PYTHONPATH"] = str(ROOT / "fastapi")
    for name, value in env.items():
        if value is None:
            full.pop(name, None)
        else:
            full[name] = value
    log = workdir / f"{uuid.uuid4().hex}.log"
    with open(log, "wb") as sink:
        proc = subprocess.Popen(build_command(stack, port, workdir, module), cwd=cwd, env=full, stdout=sink, stderr=subprocess.STDOUT)
    return proc, port, db, log, cwd


def start_server(stack: str, workdir: Path, db: Path | None = None, *, cwd: Path | None = None, module: bool = False, **env: str | None) -> Server:
    for attempt in range(3):
        proc, port, db, log, cwd = launch(stack, workdir, db, cwd=cwd, module=module, **env)
        url = f"http://127.0.0.1:{port}"
        client = httpx.Client(base_url=url, timeout=15)
        deadline = time.time() + 60
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            try:
                if client.get("/healthz").status_code == 200:
                    return Server(stack, url, db, proc, log, cwd, client)
            except httpx.TransportError:
                time.sleep(0.2)
        else:
            proc.kill()
            raise RuntimeError(f"{stack} did not start")
        client.close()
        output = log.read_text(errors="replace")
        if "already in use" not in output or attempt == 2:
            raise RuntimeError(f"{stack} exited with code {proc.returncode}:\n{output}")
    raise AssertionError("unreachable")


def run_until_exit(stack: str, workdir: Path, *, module: bool = False, timeout: float = 30, **env: str | None) -> tuple[int, str]:
    proc, _port, _db, log, _cwd = launch(stack, workdir, module=module, **env)
    try:
        code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        raise AssertionError(f"{stack} kept running instead of exiting:\n{log.read_text(errors='replace')}") from None
    return code, log.read_text(errors="replace")


@pytest.fixture(scope="session")
def workdir():
    path = Path(tempfile.mkdtemp(prefix="receivers-"))
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture(scope="session", params=STACKS)
def srv(request, workdir):
    server = start_server(request.param, workdir)
    yield server
    server.stop()


@pytest.fixture
def make_server(srv, workdir):
    started: list[Server] = []

    def factory(db: Path | None = None, **env: str | None) -> Server:
        server = start_server(srv.stack, workdir, db, **env)
        started.append(server)
        return server

    yield factory
    for server in started:
        if server.proc.poll() is None:
            server.stop()


def sign(webhook_id: str, timestamp: int | str, body: bytes, secret: str = SECRET) -> str:
    key = base64.b64decode(secret.removeprefix("whsec_"))
    digest = hmac.new(key, f"{webhook_id}.{timestamp}.".encode() + body, hashlib.sha256).digest()
    return "v1," + base64.b64encode(digest).decode()


def now_ts() -> int:
    return int(time.time())


def iso(offset_seconds: float = 0, base: datetime | None = None) -> str:
    moment = (base or datetime(2026, 11, 30, 15, 0, 0, tzinfo=UTC)) + timedelta(seconds=offset_seconds)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def envelope(field_name: str, event: str | None, payload: dict, ts: str | None = None) -> dict:
    document: dict = {"field": field_name, "timestamp": ts or iso(), "payload": payload}
    if event is not None:
        document["event"] = event
    return document


def message_event(message_id: str, status: str, offset: float, channel: str = "sms", **extra) -> dict:
    payload = {
        "updated_at": iso(offset),
        "account_id": "7ba7b820-9dad-11d1-80b4-00c04fd430c8",
        "message_id": message_id,
        "template_id": "9ba7b840-9dad-11d1-80b4-00c04fd430c8",
        "template_name": "sent_Order_Shipped",
        "outbound_number": "+14155550100",
        "message_status": status,
        "channel": channel,
        "body": None,
        **extra,
    }
    return envelope("message", f"message.{status.lower()}", payload, iso(offset))


def deliver(server: Server, document: dict | bytes, webhook_id: str | None = None, *, version: int = 2, secret: str = SECRET, timestamp: int | None = None, headers: dict | None = None, signature: str | None = None, drop: tuple = ()) -> httpx.Response:
    body = document if isinstance(document, bytes) else json.dumps(document).encode()
    event_id = webhook_id or str(uuid.uuid4())
    ts = now_ts() if timestamp is None else timestamp
    if version == 2:
        sent = {"webhook-id": event_id, "webhook-timestamp": str(ts), "webhook-signature": signature or sign(event_id, ts, body, secret)}
    else:
        config_id = "cfg-" + str(uuid.uuid4())
        sent = {"X-Webhook-ID": config_id, "X-Webhook-Event-ID": event_id, "X-Webhook-Timestamp": str(ts), "X-Webhook-Attempt": "1", "X-Webhook-Signature": signature or sign(config_id, ts, body, secret)}
    for name in drop:
        sent.pop(name, None)
    sent.update(headers or {})
    sent["Content-Type"] = "application/json"
    return server.client.post("/webhooks/sent", content=body, headers=sent)


def admin(server: Server, path: str, token: str | None = ADMIN, **params) -> httpx.Response:
    headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
    return server.client.get(path, headers=headers, params={k: v for k, v in params.items() if v is not None})


def raw_request(server: Server, method: str, path: str, headers: dict | None = None, body: bytes = b"") -> tuple[int, dict[str, str], bytes]:
    """Sends a request without any URL rewriting, for paths and headers that httpx would normalise."""
    host, port = server.url.removeprefix("http://").split(":")
    connection = http.client.HTTPConnection(host, int(port), timeout=15)
    try:
        connection.putrequest(method, path, skip_accept_encoding=True)
        for name, value in (headers or {}).items():
            connection.putheader(name, value)
        if body or method in ("POST", "PUT", "PATCH"):
            connection.putheader("Content-Length", str(len(body)))
        connection.endheaders(body)
        response = connection.getresponse()
        return response.status, {k.lower(): v for k, v in response.getheaders()}, response.read()
    finally:
        connection.close()
