import ast
import hashlib
import itertools
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from conftest import OTHER_SECRET, ROOT, SECRET, admin, free_port, sign

SCRIPTS = ROOT / "scripts"
SCRIPT_FILES = ["sentsim.py", "simulate.py", "replay.py", "seed_demo.py"]
SCENARIOS = [
    "delivered",
    "reroute",
    "failed",
    "blocked",
    "filtered",
    "reply-confirm",
    "reply-reschedule",
    "reply-question",
    "stop",
    "dental-reminder",
    "bad-signature",
    "old-timestamp",
    "duplicate",
    "missing-headers",
    "wrong-secret",
]
LINE = re.compile(r"^(?P<label>.+) -> (?P<status>\d{3}) (?P<answer>\{.*\})$")
SIGNATURE = re.compile(r"^v1,[A-Za-z0-9+/]{43}=$")
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
QUESTION = "Can I move my cleaning to Friday?"
NO_SENDER = "No sender number is active."
BUSINESS_NUMBER = "+18005550100"
phones = itertools.count(2000)


def phone() -> str:
    return f"+1415555{next(phones)}"


def run_script(name: str, *args: str, cwd: Path, env: dict | None = None) -> subprocess.CompletedProcess:
    full = {**os.environ, **(env or {})}
    return subprocess.run([sys.executable, str(SCRIPTS / name), *args], cwd=cwd, env=full, capture_output=True, text=True, timeout=120)


def simulate(srv, scenario: str, *args: str, cwd: Path, secret: str = SECRET) -> subprocess.CompletedProcess:
    return run_script("simulate.py", "--url", srv.url + "/webhooks/sent", "--secret", secret, "--scenario", scenario, *args, cwd=cwd)


def answers(result: subprocess.CompletedProcess) -> list:
    """The printed lines as (label, status, answer) triples. A line that does not fit fails here."""
    parsed = []
    for line in result.stdout.splitlines():
        match = LINE.match(line)
        assert match, f"unexpected line: {line!r}\nstderr: {result.stderr}"
        parsed.append((match["label"], int(match["status"]), json.loads(match["answer"])))
    return parsed


def stored(srv, parsed: list) -> list:
    events = {e["id"]: e for e in admin(srv, "/api/events", limit=200).json()["events"]}
    return [events[answer["eventId"]] for _label, _status, answer in parsed if "eventId" in answer]


def message_ids(events: list) -> list:
    """Ids of the outbound messages in event order, without repeats."""
    ids: list = []
    for event in events:
        if event["field"] == "message" and event["event"] != "message.received" and event["messageId"] not in ids:
            ids.append(event["messageId"])
    return ids


def message(srv, message_id: str) -> dict:
    response = admin(srv, f"/api/messages/{message_id}")
    assert response.status_code == 200, response.text
    return response.json()["message"]


def replies(srv) -> dict:
    return {r["messageId"]: r for r in admin(srv, "/api/replies", limit=200).json()["replies"]}


def opt_outs(srv) -> dict:
    return {o["phone"]: o for o in admin(srv, "/api/opt-outs", limit=200).json()["optOuts"]}


def event_count(srv) -> int:
    return admin(srv, "/api/stats").json()["events"]


def run_ok(srv, scenario: str, tmp_path: Path, *args: str) -> tuple:
    result = simulate(srv, scenario, *args, cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    parsed = answers(result)
    assert all(status == 200 and answer["result"] == "processed" for _label, status, answer in parsed)
    return parsed, stored(srv, parsed)


class Capture:
    """A local receiver that records every request and always answers processed."""

    def __init__(self) -> None:
        self.requests: list = []
        capture = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["Content-Length"]))
                capture.requests.append((self.path, list(self.headers.items()), body))
                answer = b'{"result":"processed","eventId":"captured"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)

            def log_message(self, *args) -> None:
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/hooks/sent"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def documents(self) -> list:
        return [json.loads(body) for _path, _headers, body in self.requests]

    def headers(self, index: int) -> dict:
        return dict(self.requests[index][1])


@pytest.fixture
def capture():
    sink = Capture()
    yield sink
    sink.server.shutdown()
    sink.server.server_close()


def test_list_prints_every_scenario_with_one_sentence(tmp_path):
    result = run_script("simulate.py", "--list", cwd=tmp_path)
    assert result.returncode == 0 and result.stderr == ""
    rows = [line.split(None, 1) for line in result.stdout.splitlines()]
    assert [name for name, _text in rows] == SCENARIOS
    for _name, text in rows:
        assert text.endswith(".") and text.count(". ") == 0 and len(text.split()) >= 5


@pytest.mark.parametrize("name", ["simulate.py", "replay.py", "seed_demo.py"])
def test_help_explains_the_options(name, tmp_path):
    result = run_script(name, "--help", cwd=tmp_path)
    assert result.returncode == 0 and result.stdout.startswith("usage:")
    assert "--url" in result.stdout and "--secret" in result.stdout


@pytest.mark.parametrize("name", SCRIPT_FILES)
def test_scripts_compile_and_use_only_python_39_syntax(name, tmp_path):
    compiled = subprocess.run([sys.executable, "-m", "py_compile", str(SCRIPTS / name)], env={**os.environ, "PYTHONPYCACHEPREFIX": str(tmp_path)}, capture_output=True, text=True)
    assert compiled.returncode == 0, compiled.stderr
    ast.parse((SCRIPTS / name).read_text(), feature_version=(3, 9))


@pytest.mark.parametrize("name", SCRIPT_FILES)
def test_scripts_follow_the_writing_rules(name):
    text = (SCRIPTS / name).read_text()
    assert not re.search("[\u2013\u2014]", text)
    placeholders = "|".join(" ".join(pair) for pair in [("john", "doe"), ("jane", "doe"), ("lorem", "ipsum"), ("foo", "bar")])
    assert not re.search(placeholders, text, re.I)


def test_delivered_ends_delivered_on_sms(srv, tmp_path):
    parsed, events = run_ok(srv, "delivered", tmp_path)
    assert [label for label, _s, _a in parsed] == ["queued", "routed (sms)", "sent (sms)", "delivered (sms)"]
    assert [e["event"] for e in events] == ["message.queued", "message.routed", "message.sent", "message.delivered"]
    (message_id,) = message_ids(events)
    row = message(srv, message_id)
    assert row["status"] == "DELIVERED" and row["channel"] == "sms" and row["templateName"] == "appointment_reminder"
    assert events[-1]["payload"]["body"].startswith("Hi Emily, this is Maple Street Dental.")


def test_reroute_fails_on_whatsapp_and_ends_delivered_on_sms(srv, tmp_path):
    parsed, events = run_ok(srv, "reroute", tmp_path)
    labels = [label for label, _s, _a in parsed]
    assert labels == ["queued", "routed (whatsapp)", "failed (whatsapp) DELIVERY_010", "queued", "routed (sms)", "sent (sms)", "delivered (sms)"]
    (message_id,) = message_ids(events)
    assert events[2]["payload"]["reason_code"] == "DELIVERY_010"
    row = message(srv, message_id)
    assert row["status"] == "DELIVERED" and row["channel"] == "sms" and row["reasonCode"] is None


def test_failed_keeps_the_reason_code_and_a_plain_reason(srv, tmp_path):
    parsed, events = run_ok(srv, "failed", tmp_path)
    assert parsed[-1][0] == "failed (sms) DELIVERY_003"
    row = message(srv, message_ids(events)[0])
    assert row["status"] == "FAILED" and row["reasonCode"] == "DELIVERY_003" and row["reason"] == NO_SENDER and row["channel"] == "sms"


@pytest.mark.parametrize("scenario,status,code", [("blocked", "BLOCKED", "BUSINESS_003"), ("filtered", "FILTERED", "BUSINESS_004")])
def test_blocked_and_filtered_stop_before_a_channel_is_chosen(srv, tmp_path, scenario, status, code):
    parsed, events = run_ok(srv, scenario, tmp_path)
    assert [label for label, _s, _a in parsed] == ["queued", f"{status.lower()} {code}"]
    row = message(srv, message_ids(events)[0])
    assert row["status"] == status and row["reasonCode"] == code and row["channel"] is None and row["reason"].endswith(".")


@pytest.mark.parametrize("scenario,text", [("reply-confirm", "C"), ("reply-reschedule", "R"), ("reply-question", QUESTION)])
def test_replies_are_stored_for_the_patient_number(srv, tmp_path, scenario, text):
    number = phone()
    parsed, events = run_ok(srv, scenario, tmp_path, "--phone", number)
    assert len(parsed) == 1 and parsed[0][0].startswith("reply ")
    reply = replies(srv)[events[0]["messageId"]]
    assert reply["text"] == text and reply["from"] == number and reply["to"] == BUSINESS_NUMBER
    assert reply["channel"] == "sms" and reply["complianceKeyword"] is False


def test_stop_flags_the_reply_and_sets_the_opt_out(srv, tmp_path):
    number = phone()
    parsed, events = run_ok(srv, "stop", tmp_path, "--phone", number)
    assert [label for label, _s, _a in parsed] == ['reply "STOP"', "opt_out"]
    assert events[1]["field"] == "contact" and events[1]["event"] == "contact.opt_out"
    assert replies(srv)[events[0]["messageId"]]["complianceKeyword"] is True
    row = opt_outs(srv)[number]
    assert row["optedOut"] is True and row["source"] == "INBOUND_KEYWORD"


def test_dental_reminder_runs_a_morning_for_five_patients(srv, tmp_path):
    first, first_events = run_ok(srv, "dental-reminder", tmp_path)
    second, second_events = run_ok(srv, "dental-reminder", tmp_path)
    assert len(first) == len(second) == 26
    ids = message_ids(first_events)
    assert len(ids) == 5 and not set(ids) & set(message_ids(second_events))
    statuses = [(message(srv, i)["status"], message(srv, i)["channel"]) for i in ids]
    assert statuses == [("DELIVERED", "sms"), ("DELIVERED", "sms"), ("DELIVERED", "sms"), ("FAILED", "sms"), ("DELIVERED", "sms")]
    assert message(srv, ids[3])["reasonCode"] == "DELIVERY_003"
    numbers = [next(e for e in first_events if e["messageId"] == i and e["event"] == "message.queued")["payload"]["outbound_number"] for i in ids]
    assert numbers == [f"+1415555010{n}" for n in range(5)]
    assert len({e["payload"]["body"] for e in first_events if e["event"] == "message.delivered"}) == 4
    found = replies(srv)
    texts = {found[e["messageId"]]["text"]: found[e["messageId"]] for e in first_events if e["event"] == "message.received"}
    assert set(texts) == {"C", QUESTION, "STOP"}
    assert texts["STOP"]["complianceKeyword"] is True and texts["C"]["complianceKeyword"] is False
    assert opt_outs(srv)["+14155550104"]["optedOut"] is True


def test_duplicate_is_answered_as_a_duplicate_and_stored_once(srv, tmp_path):
    result = simulate(srv, "duplicate", cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    (first, second) = answers(result)
    assert first[2]["result"] == "processed" and second[1:] == (200, {"result": "duplicate", "eventId": first[2]["eventId"]})
    events = admin(srv, "/api/events", limit=200).json()["events"]
    assert [e["id"] for e in events].count(first[2]["eventId"]) == 1


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize(
    "scenario,status,code",
    [("bad-signature", 401, "signature_mismatch"), ("old-timestamp", 401, "timestamp_out_of_range"), ("missing-headers", 400, "missing_headers"), ("wrong-secret", 401, "signature_mismatch")],
)
def test_refusal_demos_print_their_code_and_store_nothing(srv, tmp_path, scenario, status, code, legacy):
    before = event_count(srv)
    result = simulate(srv, scenario, *(["--legacy"] if legacy else []), cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    ((_label, got, answer),) = answers(result)
    assert got == status and answer["code"] == code
    assert event_count(srv) == before


def test_an_unexpected_answer_makes_the_exit_code_1(srv, tmp_path):
    result = simulate(srv, "delivered", cwd=tmp_path, secret=OTHER_SECRET)
    assert result.returncode == 1
    lines = result.stdout.splitlines()
    assert len(lines) == 4 and all("-> 401" in line and line.endswith("(expected 200 processed)") for line in lines)
    assert result.stderr.count("\n") == 1 and result.stderr.startswith("Error: 4 of 4 answers")


def test_legacy_deliveries_are_signed_and_stored_as_version_1(srv, tmp_path):
    _parsed, events = run_ok(srv, "delivered", tmp_path, "--legacy")
    assert {e["signatureVersion"] for e in events} == {1}
    _parsed, events = run_ok(srv, "delivered", tmp_path)
    assert {e["signatureVersion"] for e in events} == {2}
    result = simulate(srv, "duplicate", "--legacy", cwd=tmp_path)
    assert result.returncode == 0, result.stdout
    assert [a["result"] for _l, _s, a in answers(result)] == ["processed", "duplicate"]


def test_version_2_requests_carry_the_documented_headers_and_envelope(capture, tmp_path):
    result = run_script("simulate.py", "--url", capture.url, "--secret", SECRET, "--scenario", "reroute", "--phone", "+14155550142", cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(capture.requests) == 7
    event_ids = []
    for index, (path, headers, body) in enumerate(capture.requests):
        sent = dict(headers)
        assert path == "/hooks/sent" and sent["Content-Type"] == "application/json"
        assert sorted(name for name in sent if name.lower().startswith(("webhook", "x-webhook"))) == ["webhook-id", "webhook-signature", "webhook-timestamp"]
        assert UUID.match(sent["webhook-id"]) and SIGNATURE.match(sent["webhook-signature"])
        assert abs(int(sent["webhook-timestamp"]) - time.time()) < 30
        assert sent["webhook-signature"] == sign(sent["webhook-id"], sent["webhook-timestamp"], body)
        event_ids.append(sent["webhook-id"])
    assert len(set(event_ids)) == 7
    documents = capture.documents()
    stamps = [d["timestamp"] for d in documents]
    assert stamps == sorted(set(stamps)) and all(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", s) for s in stamps)
    assert stamps[-1] <= time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    first = documents[0]
    assert list(first) == ["field", "event", "timestamp", "payload"] and first["event"] == "message.queued"
    assert first["payload"]["body"] is None and first["payload"]["channel"] == "sent"
    failed = documents[2]["payload"]
    assert failed["message_status"] == "FAILED" and failed["channel"] == "whatsapp" and failed["reason_code"] == "DELIVERY_010"
    assert failed["outbound_number"] == "+14155550142" and failed["template_name"] == "appointment_reminder"
    assert {d["payload"]["message_id"] for d in documents} == {first["payload"]["message_id"]}
    assert documents[-1]["payload"]["body"] == "Hi Emily, this is Maple Street Dental. Your cleaning is tomorrow at 9:30 AM. Reply C to confirm or R to reschedule."


def test_legacy_requests_sign_the_configuration_id(capture, tmp_path):
    result = run_script("simulate.py", "--url", capture.url, "--secret", SECRET, "--scenario", "stop", "--legacy", cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(capture.requests) == 2
    config_ids = set()
    event_ids = set()
    for index, (_path, headers, body) in enumerate(capture.requests):
        sent = dict(headers)
        assert sorted(name for name in sent if name.lower().startswith(("webhook", "x-webhook"))) == ["X-Webhook-Attempt", "X-Webhook-Event-ID", "X-Webhook-ID", "X-Webhook-Signature", "X-Webhook-Timestamp"]
        assert sent["X-Webhook-Attempt"] == "1" and SIGNATURE.match(sent["X-Webhook-Signature"])
        assert sent["X-Webhook-Signature"] == sign(sent["X-Webhook-ID"], sent["X-Webhook-Timestamp"], body)
        config_ids.add(sent["X-Webhook-ID"])
        event_ids.add(sent["X-Webhook-Event-ID"])
    assert len(config_ids) == 1 and len(event_ids) == 2 and not config_ids & event_ids
    reply, opt_out = capture.documents()
    assert reply["event"] == "message.received" and reply["payload"]["text"] == "STOP" and reply["payload"]["outbound_number"] == BUSINESS_NUMBER
    assert reply["payload"]["inbound_number"] == "+14155550100" and set(reply["payload"]) >= {"message_id", "updated_at", "account_id", "channel", "received_at"}
    assert opt_out["field"] == "contact" and opt_out["event"] == "contact.opt_out"
    payload = opt_out["payload"]
    assert payload["from"] == "+14155550100" and payload["opt_out"] is True and payload["source"] == "INBOUND_KEYWORD"
    assert payload["message_id"] == reply["payload"]["message_id"] and payload["text"] == "STOP"


def test_every_run_uses_fresh_ids(capture, tmp_path):
    for _ in range(2):
        assert run_script("simulate.py", "--url", capture.url, "--secret", SECRET, "--scenario", "delivered", cwd=tmp_path).returncode == 0
    message_ids_seen = {d["payload"]["message_id"] for d in capture.documents()}
    event_ids = {dict(headers)["webhook-id"] for _p, headers, _b in capture.requests}
    assert len(message_ids_seen) == 2 and len(event_ids) == 8


def test_the_duplicate_retry_reuses_the_event_id_and_counts_the_attempt(capture, tmp_path):
    result = run_script("simulate.py", "--url", capture.url, "--secret", SECRET, "--scenario", "duplicate", "--legacy", cwd=tmp_path)
    assert result.returncode == 1 and len(capture.requests) == 2
    first, second = capture.headers(0), capture.headers(1)
    assert first["X-Webhook-Event-ID"] == second["X-Webhook-Event-ID"] and first["X-Webhook-ID"] == second["X-Webhook-ID"]
    assert (first["X-Webhook-Attempt"], second["X-Webhook-Attempt"]) == ("1", "2")
    assert capture.requests[0][2] == capture.requests[1][2]


def test_delay_waits_between_deliveries(srv, tmp_path):
    started = time.time()
    run_ok(srv, "delivered", tmp_path, "--delay", "0.3")
    assert time.time() - started >= 0.9


@pytest.mark.parametrize(
    "args,fragment",
    [
        (["--scenario", "nope"], 'Unknown scenario "nope"'),
        (["--url", "localhost:8000/webhooks/sent"], "The URL must start with http:// or https://"),
        (["--url", "ftp://localhost/hook"], "The URL must start with http:// or https://"),
        (["--url", "http://"], "The URL must start with http:// or https://"),
        (["--url", "http://localhost:abc/hook"], "The URL must start with http:// or https://"),
        (["--secret", "not base64!"], "The secret is not valid base64"),
        (["--secret", "whsec_"], "The secret is empty"),
        (["--phone", "4155550100"], "The phone number must be in E.164 form"),
    ],
)
def test_bad_arguments_get_one_plain_line(tmp_path, args, fragment):
    options = {"--url": "http://127.0.0.1:9/hook", "--secret": SECRET, "--scenario": "delivered", **dict(zip(args[::2], args[1::2]))}
    result = run_script("simulate.py", *[item for pair in options.items() for item in pair], cwd=tmp_path)
    assert result.returncode == 2 and result.stdout == ""
    assert result.stderr.startswith("Error: ") and fragment in result.stderr and result.stderr.count("\n") == 1
    assert SECRET not in result.stderr


@pytest.mark.parametrize("args", [[], ["--url", "http://localhost:1/hook"], ["--scenario", "delivered", "--secret", SECRET], ["--list", "--bogus"], ["--delay", "-1", "--list"], ["--delay", "soon", "--list"]])
def test_missing_or_malformed_options_are_a_usage_error(tmp_path, args):
    result = run_script("simulate.py", *args, cwd=tmp_path)
    assert result.returncode == 2 and result.stdout == "" and "error:" in result.stderr


def test_an_unreachable_receiver_is_one_plain_line_and_exit_1(tmp_path):
    port = free_port()
    result = run_script("simulate.py", "--url", f"http://127.0.0.1:{port}/webhooks/sent", "--secret", SECRET, "--scenario", "delivered", cwd=tmp_path)
    assert result.returncode == 1 and result.stdout == ""
    assert result.stderr == f"Error: Could not reach 127.0.0.1:{port}: the connection was refused.\n"


def test_a_receiver_that_does_not_answer_json_is_reported_as_unexpected(tmp_path):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]

        def answer_once() -> None:
            connection, _ = listener.accept()
            with connection:
                connection.recv(65536)
                connection.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 11\r\nConnection: close\r\n\r\nbad gateway")

        threading.Thread(target=answer_once, daemon=True).start()
        result = run_script("simulate.py", "--url", f"http://127.0.0.1:{port}/", "--secret", SECRET, "--scenario", "reply-confirm", cwd=tmp_path)
    assert result.returncode == 1
    assert result.stdout == 'reply "C" -> 502 bad gateway  (expected 200 processed)\n'


def first_event_id(srv, tmp_path) -> str:
    return run_ok(srv, "delivered", tmp_path)[1][0]["id"]


def replay(srv, tmp_path, event_id: str, *args: str, db=None, secret: str = SECRET) -> subprocess.CompletedProcess:
    return run_script("replay.py", "--db", str(db or srv.db), "--event-id", event_id, "--url", srv.url + "/webhooks/sent", "--secret", secret, *args, cwd=tmp_path)


def count_for(srv, message_id: str) -> int:
    return len(admin(srv, "/api/events", messageId=message_id, limit=200).json()["events"])


@pytest.mark.parametrize("legacy", [False, True])
def test_replay_answers_duplicate_by_default_and_processes_again_with_a_new_id(srv, tmp_path, legacy):
    flags = ["--legacy"] if legacy else []
    event_id = first_event_id(srv, tmp_path)
    message_id = admin(srv, "/api/events", limit=1).json()["events"][0]["messageId"]
    before = count_for(srv, message_id)
    again = replay(srv, tmp_path, event_id, *flags)
    assert again.returncode == 0, again.stdout + again.stderr
    assert answers(again) == [("replay", 200, {"result": "duplicate", "eventId": event_id})]
    assert count_for(srv, message_id) == before
    fresh = replay(srv, tmp_path, event_id, "--new-id", *flags)
    assert fresh.returncode == 0, fresh.stdout + fresh.stderr
    ((_label, status, answer),) = answers(fresh)
    assert status == 200 and answer["result"] == "processed" and answer["eventId"] != event_id
    assert count_for(srv, message_id) == before + 1


def test_replay_reports_an_unknown_event_and_a_missing_file(srv, tmp_path):
    unknown = replay(srv, tmp_path, "no-such-event")
    assert unknown.returncode == 2 and unknown.stdout == ""
    assert unknown.stderr == f"Error: The database {srv.db} has no event with the id no-such-event.\n"
    missing = tmp_path / "missing.db"
    result = replay(srv, tmp_path, "any", db=missing)
    assert result.returncode == 2 and result.stdout == ""
    assert result.stderr == f"Error: The database file {missing} does not exist.\n" and not missing.exists()


def test_replay_reports_a_file_that_is_not_a_receiver_database(srv, tmp_path):
    other = tmp_path / "other.db"
    sqlite3.connect(other).close()
    result = replay(srv, tmp_path, "any", db=other)
    assert result.returncode == 1 and result.stderr.startswith("Error: Could not read the events table of ") and result.stderr.count("\n") == 1


def test_replay_exits_1_when_the_receiver_refuses(srv, tmp_path):
    event_id = first_event_id(srv, tmp_path)
    result = replay(srv, tmp_path, event_id, secret=OTHER_SECRET)
    assert result.returncode == 1
    ((_label, status, answer),) = answers(result)
    assert status == 401 and answer["code"] == "signature_mismatch"


def test_replay_sends_the_stored_text_unchanged_with_a_fresh_signature(capture, tmp_path):
    db = tmp_path / "events.db"
    raw = '{ "field":"message",  "event":"message.delivered",\n "timestamp":"2026-11-30T15:00:00Z", "payload":{"message_id":"m-1","text":"caf\u00e9 \u2615"} }'
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE events (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, body TEXT NOT NULL)")
    con.execute("INSERT INTO events (id, body) VALUES ('evt-1', ?)", (raw,))
    con.commit()
    con.close()
    digest = hashlib.sha256(db.read_bytes()).hexdigest()
    run = lambda *extra: run_script("replay.py", "--db", str(db), "--event-id", "evt-1", "--url", capture.url, "--secret", SECRET, *extra, cwd=tmp_path)
    assert run().returncode == 0 and run("--new-id").returncode == 0 and run("--legacy").returncode == 0
    assert [body for _p, _h, body in capture.requests] == [raw.encode("utf-8")] * 3
    default, renewed, legacy = (capture.headers(i) for i in range(3))
    assert default["webhook-id"] == "evt-1" and renewed["webhook-id"] != "evt-1" and UUID.match(renewed["webhook-id"])
    assert abs(int(default["webhook-timestamp"]) - time.time()) < 30
    assert default["webhook-signature"] == sign("evt-1", default["webhook-timestamp"], raw.encode("utf-8"))
    assert legacy["X-Webhook-Event-ID"] == "evt-1" and legacy["X-Webhook-ID"] != "evt-1"
    assert legacy["X-Webhook-Signature"] == sign(legacy["X-Webhook-ID"], legacy["X-Webhook-Timestamp"], raw.encode("utf-8"))
    assert hashlib.sha256(db.read_bytes()).hexdigest() == digest


def test_replay_arguments_are_required_and_checked(tmp_path):
    assert run_script("replay.py", cwd=tmp_path).returncode == 2
    result = run_script("replay.py", "--db", "x.db", "--event-id", "e", "--url", "nope", "--secret", SECRET, cwd=tmp_path)
    assert result.returncode == 2 and result.stderr.startswith("Error: The URL must start with")
    result = run_script("replay.py", "--db", "x.db", "--event-id", "e", "--url", "http://127.0.0.1:9/", "--secret", "%%%", cwd=tmp_path)
    assert result.returncode == 2 and "The secret is not valid base64" in result.stderr


def test_seed_demo_fills_the_dashboard_and_is_safe_to_run_twice(srv, tmp_path):
    args = ["--url", srv.url + "/webhooks/sent", "--secret", SECRET]
    first = run_script("seed_demo.py", *args, cwd=tmp_path)
    assert first.returncode == 0, first.stdout + first.stderr
    assert {a["result"] for _l, _s, a in answers(first)} <= {"processed", "duplicate"}
    second = run_script("seed_demo.py", *args, cwd=tmp_path)
    assert second.returncode == 0, second.stdout + second.stderr
    again = answers(second)
    assert len(again) == len(answers(first)) == 34 and {a["result"] for _l, _s, a in again} == {"duplicate"}
    labels = [label for label, _s, _a in again]
    assert labels[0].startswith("Grace Liu: queued") and labels[-1] == "Sofia Alvarez: opt_out"
    events = stored(srv, again)
    found = replies(srv)
    texts = {r["text"] for r in found.values()}
    assert {"Do I need to bring my insurance card?", "STOP", "C", QUESTION} <= texts
    assert opt_outs(srv)["+14155550112"]["optedOut"] is True and opt_outs(srv)["+14155550104"]["optedOut"] is True
    by_phone = {}
    for event in events:
        if event["event"] == "message.queued":
            by_phone[event["payload"]["outbound_number"]] = message(srv, event["messageId"])
    assert by_phone["+14155550110"]["status"] == "FAILED" and by_phone["+14155550110"]["reasonCode"] == "DELIVERY_003"
    assert by_phone["+14155550113"]["status"] == "BLOCKED" and by_phone["+14155550113"]["reasonCode"] == "BUSINESS_003"
    assert by_phone["+14155550102"]["status"] == "DELIVERED" and by_phone["+14155550102"]["channel"] == "sms"
    older = [e for e in events if e["payload"].get("outbound_number") == "+14155550110"][0]
    morning = [e for e in events if e["payload"].get("outbound_number") == "+14155550100"][0]
    assert older["timestamp"] < morning["timestamp"]


def test_every_script_runs_from_any_directory_and_keeps_secrets_out_of_output(srv, tmp_path):
    elsewhere = tmp_path / "some" / "other" / "place"
    elsewhere.mkdir(parents=True)
    result = simulate(srv, "delivered", cwd=elsewhere)
    assert result.returncode == 0 and SECRET not in result.stdout + result.stderr
    assert uuid.UUID(answers(result)[0][2]["eventId"])
