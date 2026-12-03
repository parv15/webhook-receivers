import signal
import socket
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from alert_sink import AlertSink, mid, opt_event, reply_event, wait_until
from conftest import admin, deliver, envelope, iso, message_event, run_until_exit, start_server

FAST = {"ALERT_BACKOFF_MS": "50", "ALERT_TIMEOUT_MS": "300", "ALERT_RETRY_ATTEMPTS": "3"}
MESSAGE = "8ba7b830-9dad-11d1-80b4-00c04fd430c8"


@pytest.fixture
def sink():
    server = AlertSink().start()
    yield server
    server.stop()


@pytest.fixture
def alerting(make_server, sink):
    return make_server(ALERT_WEBHOOK_URL=sink.url, **FAST)


def outbox(server, columns: str = "kind, message_id, text, attempts, sent_at, failed_at, last_error") -> list[tuple]:
    return server.sql(f"SELECT {columns} FROM outbox ORDER BY id")


def failure(status: str, message_id: str = MESSAGE, offset: int = 5, **extra) -> dict:
    return message_event(message_id, status, offset, "sms", **extra)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

URL_SENTENCE = "ALERT_WEBHOOK_URL must be an https:// address, or an http:// address on localhost."


@pytest.mark.parametrize("value", ["ftp://hooks.example/x", "http://hooks.example/x", "hooks.example/x", "https://", "https:///x", "http://", "http://localhost.evil.example/x", "http://127.0.0.1.evil.example/x", "http://[::2]/x", "//hooks.example/x", "javascript:alert(1)"])
def test_an_alert_address_that_is_not_https_or_local_stops_the_server(srv, workdir, value):
    code, output = run_until_exit(srv.stack, workdir, ALERT_WEBHOOK_URL=value, module=srv.stack == "fastapi")
    assert code == 1, (value, output)
    assert output.strip().splitlines()[-1].strip() == URL_SENTENCE
    assert value not in output.replace(URL_SENTENCE, "")


@pytest.mark.parametrize("value", ["https://hooks.slack.example/services/T0/B0/token", "http://localhost:9/x", "http://127.0.0.1:9/x", "http://[::1]:9/x", "https://hooks.example:8443/a?b=c", "", "   "])
def test_valid_alert_addresses_and_an_empty_one_start_the_server(make_server, value):
    server = make_server(ALERT_WEBHOOK_URL=value)
    assert server.client.get("/healthz").status_code == 200
    server.stop()
    assert not value.strip() or value not in server.output()


NUMBERS = {
    "ALERT_RETRY_ATTEMPTS": (["0", "21", "abc", "-1", "1.5", "+3"], "ALERT_RETRY_ATTEMPTS must be a whole number from 1 to 20."),
    "ALERT_BACKOFF_MS": (["-1", "3600001", "abc", "1.5", "5s"], "ALERT_BACKOFF_MS must be a whole number from 0 to 3600000."),
    "ALERT_TIMEOUT_MS": (["99", "60001", "0", "abc", "10s"], "ALERT_TIMEOUT_MS must be a whole number from 100 to 60000."),
}


@pytest.mark.parametrize("name", list(NUMBERS))
def test_bad_alert_numbers_stop_the_server_with_one_plain_sentence(srv, workdir, name):
    values, sentence = NUMBERS[name]
    for value in values:
        code, output = run_until_exit(srv.stack, workdir, module=srv.stack == "fastapi", **{name: value})
        assert code == 1, (name, value, output)
        assert output.strip().splitlines()[-1].strip() == sentence


@pytest.mark.parametrize("name,value", [("ALERT_RETRY_ATTEMPTS", "1"), ("ALERT_RETRY_ATTEMPTS", "20"), ("ALERT_BACKOFF_MS", "0"), ("ALERT_BACKOFF_MS", "3600000"), ("ALERT_TIMEOUT_MS", "100"), ("ALERT_TIMEOUT_MS", "60000"), ("ALERT_TIMEOUT_MS", " 500 "), ("ALERT_RETRY_ATTEMPTS", "")])
def test_alert_numbers_at_the_edges_are_accepted(make_server, name, value):
    assert make_server(**{name: value}).client.get("/healthz").status_code == 200


def test_the_alert_tables_exist_even_when_alerts_are_off(make_server):
    server = make_server()
    outbox_columns = [(r[1], r[2], r[3], r[5]) for r in server.sql("PRAGMA table_info(outbox)")]
    assert outbox_columns == [("id", "INTEGER", 0, 1), ("event_id", "TEXT", 1, 0), ("kind", "TEXT", 1, 0), ("message_id", "TEXT", 0, 0), ("text", "TEXT", 1, 0), ("created_at", "TEXT", 1, 0), ("attempts", "INTEGER", 1, 0), ("next_attempt_at", "TEXT", 1, 0), ("sent_at", "TEXT", 0, 0), ("failed_at", "TEXT", 0, 0), ("last_error", "TEXT", 0, 0)]
    assert [(r[1], r[2], r[3], r[5]) for r in server.sql("PRAGMA table_info(resolved)")] == [("item_id", "TEXT", 0, 1), ("resolved_at", "TEXT", 1, 0)]
    assert "outbox_due" in {r[1] for r in server.sql("PRAGMA index_list(outbox)")}
    assert any(r[2] for r in server.sql("PRAGMA index_list(outbox)")), "a unique index guards the event id"
    assert admin(server, "/api/stats").json()["events"] == 0


def test_nothing_is_queued_while_alerts_are_off(make_server):
    server = make_server()
    deliver(server, failure("FAILED", reason_code="DELIVERY_003", reason="No sender."))
    deliver(server, reply_event("Can I move my cleaning?"))
    deliver(server, opt_event("+14155550148", True))
    assert outbox(server) == []
    assert admin(server, "/api/attention").json()["outbox"] == {"enabled": False, "pending": 0, "sent": 0, "failed": 0, "lastError": None}


# ---------------------------------------------------------------------------
# What creates an alert, and the exact text
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "status,word,extra,expected",
    [
        ("FAILED", "failed", {"reason_code": "DELIVERY_003", "reason": "No sender number is active."}, f"Message failed ({MESSAGE}) to +1******0100 on sms. DELIVERY_003: No sender number is active."),
        ("BLOCKED", "blocked", {"reason_code": "BUSINESS_003", "reason": "The account balance is too low."}, f"Message blocked ({MESSAGE}) to +1******0100 on sms. BUSINESS_003: The account balance is too low."),
        ("FILTERED", "filtered", {"reason_code": "BUSINESS_004", "reason": "The recipient opted out."}, f"Message filtered ({MESSAGE}) to +1******0100 on sms. BUSINESS_004: The recipient opted out."),
        ("FAILED", "failed", {}, f"Message failed ({MESSAGE}) to +1******0100 on sms."),
        ("FAILED", "failed", {"reason_code": "DELIVERY_010"}, f"Message failed ({MESSAGE}) to +1******0100 on sms. DELIVERY_010"),
        ("FAILED", "failed", {"reason": "Handset was off."}, f"Message failed ({MESSAGE}) to +1******0100 on sms. Handset was off."),
        ("FAILED", "failed", {"reason_code": "", "reason": ""}, f"Message failed ({MESSAGE}) to +1******0100 on sms."),
        ("FAILED", "failed", {"reason_code": 7, "reason": ["x"]}, f"Message failed ({MESSAGE}) to +1******0100 on sms."),
        ("FAILED", "failed", {"outbound_number": None}, f"Message failed ({MESSAGE}) on sms."),
        ("FAILED", "failed", {"outbound_number": 5}, f"Message failed ({MESSAGE}) on sms."),
        ("FAILED", "failed", {"outbound_number": "12345"}, f"Message failed ({MESSAGE}) to ***** on sms."),
        ("FAILED", "failed", {"outbound_number": "+1415555"}, f"Message failed ({MESSAGE}) to +1**5555 on sms."),
        ("FAILED", "failed", {"outbound_number": "+442071838750"}, f"Message failed ({MESSAGE}) to +4*******8750 on sms."),
    ],
)
def test_a_failed_blocked_or_filtered_message_queues_one_alert_with_the_exact_text(alerting, sink, status, word, extra, expected):
    assert deliver(alerting, failure(status, **extra)).status_code == 200
    assert sink.wait_for(1)
    assert sink.texts() == [expected]
    number = extra.get("outbound_number", "+14155550100")
    assert not (isinstance(number, str) and len(number) > 6 and number in sink.texts()[0])
    assert [row[:3] for row in outbox(alerting)] == [(word, MESSAGE, expected)]


def test_the_channel_is_left_out_when_routing_has_not_picked_one(alerting, sink):
    for index, channel in enumerate(["sent", "auto", "SENT", "Auto", None, 5, "whatsapp"]):
        deliver(alerting, message_event(mid(), "FAILED", 5 + index, channel, reason_code="X"))
    assert sink.wait_for(7)
    texts = sink.texts()
    assert all(text.endswith(" to +1******0100. X") for text in texts[:6]), texts
    assert texts[6].endswith(" to +1******0100 on whatsapp. X")


def test_the_alert_request_is_a_json_post_with_only_the_text(alerting, sink):
    deliver(alerting, failure("FAILED", reason_code="DELIVERY_003", reason="No sender number is active."))
    assert sink.wait_for(1)
    request = sink.requests[0]
    assert request["path"].startswith("/services/T0MAPLE/B0DENTAL/")
    assert request["headers"]["content-type"].split(";")[0] == "application/json"
    assert set(request["body"]) == {"text"}
    assert request["raw"].decode("utf-8")


def test_other_message_events_and_event_families_queue_nothing(alerting, sink):
    for status in ("QUEUED", "ROUTED", "SENT", "DELIVERED", "READ", "SCHEDULED", "CANCELLED"):
        deliver(alerting, message_event(mid(), status, 3))
    deliver(alerting, envelope("templates", "templates.rejected", {"template_name": "appointment_reminder", "status": "REJECTED"}))
    deliver(alerting, envelope("channel", "channel.deactivated", {"channel": "sms"}))
    deliver(alerting, envelope("link", "link.clicked", {"record_id": "A1"}))
    deliver(alerting, envelope("call", "call.failed", {"call_id": "c1"}))
    deliver(alerting, envelope("contact", "contact.updated", {"from": "+14155550148", "opt_out": True}))
    deliver(alerting, envelope("message", "message.failed", {"note": "no id and no status"}))
    time.sleep(0.6)
    assert outbox(alerting) == [] and sink.requests == []


def test_a_failure_event_under_another_field_queues_nothing(alerting):
    deliver(alerting, envelope("call", "message.failed", {"message_id": mid(), "message_status": "FAILED"}))
    time.sleep(0.5)
    assert outbox(alerting) == []


# ---------------------------------------------------------------------------
# Events that are ignored by the projection do not alert
# ---------------------------------------------------------------------------


def test_a_late_failure_after_delivery_and_an_older_failure_do_not_alert(alerting, sink):
    message_id = mid()
    deliver(alerting, message_event(message_id, "DELIVERED", 10, "sms"))
    deliver(alerting, message_event(message_id, "FAILED", 20, "whatsapp", reason_code="DELIVERY_010"))
    other = mid()
    deliver(alerting, message_event(other, "SENT", 50, "sms"))
    deliver(alerting, message_event(other, "FAILED", 5, "sms", reason_code="DELIVERY_010"))
    time.sleep(0.6)
    assert outbox(alerting) == [] and sink.requests == []


def test_a_failed_first_event_and_a_later_rerouted_failure_each_alert_once(alerting, sink):
    message_id = mid()
    deliver(alerting, message_event(message_id, "ROUTED", 1, "whatsapp"))
    deliver(alerting, message_event(message_id, "FAILED", 2, "whatsapp", reason_code="DELIVERY_010", reason="Not reachable."))
    deliver(alerting, message_event(message_id, "QUEUED", 3, "sent"))
    deliver(alerting, message_event(message_id, "FAILED", 4, "sms", reason_code="DELIVERY_003", reason="No sender."))
    assert sink.wait_for(2)
    time.sleep(0.5)
    assert len(sink.requests) == 2 and "on whatsapp" in sink.texts()[0] and "on sms" in sink.texts()[1]


# ---------------------------------------------------------------------------
# Replies and opt outs
# ---------------------------------------------------------------------------


def test_a_reply_that_is_not_a_keyword_queues_one_alert_with_the_masked_sender(alerting, sink):
    deliver(alerting, reply_event("Can I move my cleaning to Friday?"))
    assert sink.wait_for(1)
    assert sink.texts() == ["Reply from +1******0148: Can I move my cleaning to Friday?"]
    assert "+14155550148" not in sink.texts()[0]
    assert outbox(alerting, "kind")[0] == ("reply",)


@pytest.mark.parametrize("text", ["STOP", "stop", " Stop ", "HELP", "info", "Unsubscribe", "CANCEL", "quit", "END", "start", "unstop", "subscribe", "stop\n", "\u00a0help\u00a0"])
def test_compliance_keyword_replies_never_alert(alerting, sink, text):
    deliver(alerting, reply_event(text))
    time.sleep(0.5)
    assert outbox(alerting) == [] and sink.requests == []


@pytest.mark.parametrize("text", ["C", "R", "c.", "STOP.", "stop it please", "Yes", "", " "])
def test_replies_that_only_look_like_keywords_do_alert(alerting, sink, text):
    deliver(alerting, reply_event(text))
    assert sink.wait_for(1)
    assert sink.texts() == [f"Reply from +1******0148: {text}"]


def test_a_long_reply_is_cut_at_two_hundred_characters_and_a_missing_text_is_named(alerting, sink):
    deliver(alerting, reply_event("x" * 200))
    deliver(alerting, reply_event("y" * 201))
    deliver(alerting, reply_event("\U0001f600" * 201))
    deliver(alerting, reply_event(None))
    deliver(alerting, reply_event(42))
    assert sink.wait_for(5)
    exact, cut, emoji, none, number = sink.texts()
    assert exact == "Reply from +1******0148: " + "x" * 200
    assert cut == "Reply from +1******0148: " + "y" * 200 + "..."
    assert emoji == "Reply from +1******0148: " + "\U0001f600" * 200 + "..."
    assert none == "Reply from +1******0148: (no text)" and number == none


def test_a_reply_is_masked_whatever_the_sender_looks_like(alerting, sink):
    for number in ("+14155550148", "+442071838750", "4155550148", "123456", "1234567", "+1"):
        deliver(alerting, reply_event("hello", inbound_number=number))
    assert sink.wait_for(6)
    senders = [text.split(":")[0].removeprefix("Reply from ") for text in sink.texts()]
    assert senders == ["+1******0148", "+4*******8750", "41****0148", "******", "12*4567", "**"]


def test_the_same_inbound_message_in_two_events_alerts_once(alerting, sink):
    message_id = mid()
    deliver(alerting, reply_event("first", message_id=message_id))
    deliver(alerting, reply_event("second", message_id=message_id))
    deliver(alerting, reply_event("no sender", message_id=mid(), inbound_number=None))
    time.sleep(0.6)
    assert sink.texts() == ["Reply from +1******0148: first"]


def test_opt_outs_and_opt_ins_alert_with_the_source_and_stale_events_do_not(alerting, sink):
    phone = "+14155550148"
    deliver(alerting, opt_event(phone, True, 10))
    deliver(alerting, opt_event(phone, False, 20, source="API"))
    deliver(alerting, opt_event(phone, True, 15))
    deliver(alerting, opt_event(phone, True, 30, source=None))
    assert sink.wait_for(3)
    time.sleep(0.5)
    assert sink.texts() == ["Contact +1******0148 opted out (source INBOUND_KEYWORD).", "Contact +1******0148 opted back in (source API).", "Contact +1******0148 opted out."]
    assert [row[0] for row in outbox(alerting, "kind")] == ["opt_out"] * 3


def test_a_contact_opt_in_event_queues_the_opt_back_in_alert(alerting, sink):
    phone = "+14155550148"
    deliver(alerting, opt_event(phone, True, 10))
    deliver(alerting, opt_event(phone, False, 20, event="contact.opt_in", source="INBOUND_KEYWORD", text="START"))
    assert sink.wait_for(2)
    time.sleep(0.4)
    assert sink.texts() == ["Contact +1******0148 opted out (source INBOUND_KEYWORD).", "Contact +1******0148 opted back in (source INBOUND_KEYWORD)."]
    assert [row[0] for row in outbox(alerting, "kind")] == ["opt_out"] * 2
    assert alerting.sql("SELECT opted_out FROM opt_outs WHERE phone = ?", (phone,)) == [(0,)]


@pytest.mark.parametrize("flag,phone", [("true", "+14155550148"), (None, "+14155550148"), (True, None), (True, 5)])
def test_an_opt_out_that_is_not_stored_does_not_alert(alerting, sink, flag, phone):
    deliver(alerting, opt_event(phone, flag))
    time.sleep(0.5)
    assert outbox(alerting) == []


def test_a_stop_reply_with_its_opt_out_event_gives_one_alert_for_the_opt_out(alerting, sink):
    deliver(alerting, reply_event("STOP"))
    deliver(alerting, opt_event("+14155550148", True))
    assert sink.wait_for(1)
    time.sleep(0.4)
    assert sink.texts() == ["Contact +1******0148 opted out (source INBOUND_KEYWORD)."]


# ---------------------------------------------------------------------------
# Idempotency and atomicity
# ---------------------------------------------------------------------------


def test_a_duplicate_delivery_makes_one_alert(alerting, sink):
    event_id = mid()
    document = failure("FAILED", reason_code="DELIVERY_003", reason="No sender.")
    assert deliver(alerting, document, event_id).json()["result"] == "processed"
    assert deliver(alerting, document, event_id).json()["result"] == "duplicate"
    assert sink.wait_for(1)
    time.sleep(0.5)
    assert len(sink.requests) == 1
    assert alerting.sql("SELECT event_id FROM outbox") == [(event_id,)]


def test_eight_parallel_duplicates_make_one_alert_and_eight_events_make_eight(alerting, sink):
    event_id = mid()
    document = failure("FAILED", reason_code="DELIVERY_003")
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: deliver(alerting, document, event_id), range(8)))
    assert sorted(r.json()["result"] for r in results) == ["duplicate"] * 7 + ["processed"]
    other_ids = [mid() for _ in range(8)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda index: deliver(alerting, failure("FAILED", message_id=other_ids[index], reason_code="X"), mid()), range(8)))
    assert sink.wait_for(9)
    time.sleep(0.5)
    assert len(sink.requests) == 9
    assert alerting.sql("SELECT COUNT(*), COUNT(DISTINCT event_id) FROM outbox") == [(9, 9)]


def test_a_failing_outbox_insert_rolls_the_whole_event_back_and_the_retry_works(alerting, sink):
    message_id, event_id = mid(), mid()
    alerting.sql("CREATE TRIGGER boom_outbox BEFORE INSERT ON outbox BEGIN SELECT RAISE(ABORT, 'boom'); END")
    try:
        response = deliver(alerting, failure("FAILED", message_id=message_id, reason_code="X"), event_id)
        assert response.status_code == 500 and response.json()["code"] == "processing_failed"
        assert alerting.sql("SELECT COUNT(*) FROM events WHERE id = ?", (event_id,)) == [(0,)]
        assert alerting.sql("SELECT COUNT(*) FROM messages WHERE message_id = ?", (message_id,)) == [(0,)]
        assert alerting.client.get("/healthz").status_code == 200
    finally:
        alerting.sql("DROP TRIGGER boom_outbox")
    assert deliver(alerting, failure("FAILED", message_id=message_id, reason_code="X"), event_id).json()["result"] == "processed"
    assert sink.wait_for(1)
    time.sleep(0.4)
    assert len(sink.requests) == 1


def test_a_failing_outbox_insert_for_a_reply_leaves_no_reply_row(alerting, sink):
    document = reply_event("Can I move my cleaning?")
    alerting.sql("CREATE TRIGGER boom_outbox BEFORE INSERT ON outbox BEGIN SELECT RAISE(ABORT, 'boom'); END")
    try:
        assert deliver(alerting, document).status_code == 500
    finally:
        alerting.sql("DROP TRIGGER boom_outbox")
    assert alerting.sql("SELECT COUNT(*) FROM replies") == [(0,)]
    assert deliver(alerting, document).status_code == 200
    assert alerting.sql("SELECT COUNT(*) FROM replies") == [(1,)]


def test_a_failure_in_a_handler_step_leaves_no_outbox_row(alerting, sink):
    alerting.sql("CREATE TRIGGER boom_messages BEFORE INSERT ON messages BEGIN SELECT RAISE(ABORT, 'boom'); END")
    try:
        assert deliver(alerting, failure("FAILED", reason_code="X")).status_code == 500
    finally:
        alerting.sql("DROP TRIGGER boom_messages")
    assert outbox(alerting) == []
    time.sleep(0.4)
    assert sink.requests == []


# ---------------------------------------------------------------------------
# Delivery behaviour
# ---------------------------------------------------------------------------


def test_a_delivered_alert_is_marked_sent_with_one_attempt(alerting, sink):
    deliver(alerting, failure("FAILED", reason_code="X"))
    assert wait_until(lambda: outbox(alerting, "sent_at")[0][0] is not None)
    attempts, sent_at, failed_at, last_error = outbox(alerting, "attempts, sent_at, failed_at, last_error")[0]
    assert (attempts, failed_at, last_error) == (1, None, None)
    assert sent_at.endswith("Z")
    assert admin(alerting, "/api/attention").json()["outbox"] == {"enabled": True, "pending": 0, "sent": 1, "failed": 0, "lastError": None}


def test_alerts_arrive_in_the_order_the_events_were_stored(alerting, sink):
    ids = [mid() for _ in range(6)]
    for index, message_id in enumerate(ids):
        deliver(alerting, failure("FAILED", message_id=message_id, offset=5 + index, reason_code=f"C{index}"))
    assert sink.wait_for(6)
    assert [text.split("(")[1].split(")")[0] for text in sink.texts()] == ids


@pytest.mark.parametrize("status,error", [(500, "HTTP 500"), (503, "HTTP 503"), (404, "HTTP 404"), (302, "HTTP 302"), (301, "HTTP 301"), (400, "HTTP 400")])
def test_a_bad_status_is_retried_up_to_the_limit_and_then_marked_failed(alerting, sink, status, error):
    sink.default = (status, 0.0)
    assert deliver(alerting, failure("FAILED", reason_code="X")).status_code == 200
    assert wait_until(lambda: outbox(alerting, "failed_at")[0][0] is not None)
    attempts, sent_at, failed_at, last_error = outbox(alerting, "attempts, sent_at, failed_at, last_error")[0]
    assert (attempts, sent_at, last_error) == (3, None, error) and failed_at.endswith("Z")
    time.sleep(0.6)
    assert len(sink.requests) == 3
    assert not [r for r in sink.requests if r["path"] == "/elsewhere"]
    state = admin(alerting, "/api/attention").json()["outbox"]
    assert state == {"enabled": True, "pending": 0, "sent": 0, "failed": 1, "lastError": error}


def test_a_slow_endpoint_times_out_without_slowing_the_webhook_answer(make_server, sink):
    sink.default = (200, 3.0)
    server = make_server(ALERT_WEBHOOK_URL=sink.url, ALERT_BACKOFF_MS="50", ALERT_TIMEOUT_MS="300", ALERT_RETRY_ATTEMPTS="2")
    started = time.monotonic()
    assert deliver(server, failure("FAILED", reason_code="X")).status_code == 200
    assert time.monotonic() - started < 1.0
    assert wait_until(lambda: outbox(server, "failed_at")[0][0] is not None, 20)
    assert outbox(server, "attempts, last_error")[0] == (2, "timeout")
    started = time.monotonic()
    assert deliver(server, message_event(mid(), "QUEUED", 0)).status_code == 200
    assert time.monotonic() - started < 1.0


def test_an_unreachable_endpoint_is_a_network_error_and_never_changes_the_answer(make_server):
    with socket.socket() as closed:
        closed.bind(("127.0.0.1", 0))
        port = closed.getsockname()[1]
    server = make_server(ALERT_WEBHOOK_URL=f"http://127.0.0.1:{port}/hook", **FAST)
    responses = [deliver(server, failure("FAILED", message_id=mid(), reason_code="X")) for _ in range(3)]
    assert [r.json()["result"] for r in responses] == ["processed"] * 3
    assert wait_until(lambda: all(row[0] is not None for row in outbox(server, "failed_at")))
    assert {row[0] for row in outbox(server, "last_error")} == {"network error"}
    assert server.sql("SELECT COUNT(*) FROM events") == [(3,)]
    assert server.client.get("/healthz").status_code == 200


def test_a_failing_endpoint_then_a_working_one_ends_sent_with_the_error_cleared(alerting, sink):
    sink.plan = [(500, 0.0), (503, 0.0)]
    deliver(alerting, failure("FAILED", reason_code="X"))
    assert wait_until(lambda: outbox(alerting, "sent_at")[0][0] is not None)
    assert outbox(alerting, "attempts, failed_at, last_error")[0] == (3, None, None)
    assert len(sink.requests) == 3


def test_the_wait_between_attempts_grows_by_doubling(make_server, sink):
    sink.default = (500, 0.0)
    server = make_server(ALERT_WEBHOOK_URL=sink.url, ALERT_BACKOFF_MS="300", ALERT_TIMEOUT_MS="300", ALERT_RETRY_ATTEMPTS="4")
    deliver(server, failure("FAILED", reason_code="X"))
    assert sink.wait_for(4, 20)
    gaps = [b["at"] - a["at"] for a, b in zip(sink.requests, sink.requests[1:], strict=False)]
    assert 0.25 < gaps[0] < 0.9 and 0.55 < gaps[1] < 1.4 and 1.15 < gaps[2] < 2.4, gaps


def test_the_first_attempt_is_fast_and_the_attempt_count_never_passes_the_limit(make_server, sink):
    sink.default = (500, 0.0)
    server = make_server(ALERT_WEBHOOK_URL=sink.url, ALERT_BACKOFF_MS="0", ALERT_TIMEOUT_MS="300", ALERT_RETRY_ATTEMPTS="2")
    started = time.monotonic()
    deliver(server, failure("FAILED", reason_code="X"))
    assert sink.wait_for(1, 3) and time.monotonic() - started < 2.5
    assert wait_until(lambda: outbox(server, "failed_at")[0][0] is not None)
    time.sleep(0.8)
    assert len(sink.requests) == 2 and outbox(server, "attempts")[0] == (2,)


def test_one_failed_attempt_does_not_hold_back_later_alerts(make_server, sink):
    sink.plan = [(500, 0.0)]
    server = make_server(ALERT_WEBHOOK_URL=sink.url, ALERT_BACKOFF_MS="100", ALERT_TIMEOUT_MS="300", ALERT_RETRY_ATTEMPTS="3")
    deliver(server, failure("FAILED", reason_code="FIRST"))
    deliver(server, failure("FAILED", message_id=mid(), reason_code="SECOND"))
    assert wait_until(lambda: all(row[0] for row in outbox(server, "sent_at")), 20)
    assert len(sink.requests) == 3
    assert [row[0] for row in outbox(server, "attempts")] == [2, 1]


def test_the_alert_address_and_texts_are_never_logged_or_returned(alerting, sink):
    sink.default = (500, 0.0)
    deliver(alerting, failure("FAILED", reason_code="X"))
    assert wait_until(lambda: outbox(alerting, "failed_at")[0][0] is not None)
    bodies = [admin(alerting, path).text for path in ("/api/attention", "/api/refused", "/api/stats", "/api/events", "/api/messages")]
    alerting.stop()
    output = alerting.output()
    assert "Alert for event" in output
    for secret in ("not-a-real-token", "T0MAPLE", "B0DENTAL", "/services/"):
        assert secret not in output and all(secret not in body for body in bodies), secret
    assert "Message failed" not in output


def test_each_failed_attempt_is_logged_as_one_plain_line(alerting, sink):
    sink.default = (500, 0.0)
    event_id = mid()
    deliver(alerting, failure("FAILED", reason_code="X"), event_id)
    assert wait_until(lambda: outbox(alerting, "failed_at")[0][0] is not None)
    alerting.stop()
    lines = [line for line in alerting.output().splitlines() if "Alert for event" in line]
    assert len(lines) == 3 and all(line.endswith(f"Alert for event {event_id} failed: HTTP 500.") for line in lines)


# ---------------------------------------------------------------------------
# Restarts, shutdown and two processes
# ---------------------------------------------------------------------------


def test_pending_alerts_survive_a_restart_and_are_delivered_by_the_next_run(make_server, sink, tmp_path):
    db = tmp_path / "outbox.db"
    first = make_server(db=db, ALERT_WEBHOOK_URL="http://127.0.0.1:9/hook", ALERT_BACKOFF_MS="3600000", ALERT_TIMEOUT_MS="300", ALERT_RETRY_ATTEMPTS="5")
    deliver(first, failure("FAILED", reason_code="X"))
    assert wait_until(lambda: outbox(first, "attempts")[0][0] >= 1)
    first.stop()
    rows = outbox(first, "attempts, sent_at, failed_at, last_error, next_attempt_at")
    assert rows[0][:4] == (1, None, None, "network error") and rows[0][4] > iso(0)
    con = sqlite3.connect(db)
    con.execute("UPDATE outbox SET next_attempt_at = '2000-01-01T00:00:00.000Z'")
    con.commit()
    con.close()
    second = make_server(db=db, ALERT_WEBHOOK_URL=sink.url, **FAST)
    assert sink.wait_for(1)
    assert wait_until(lambda: outbox(second, "sent_at")[0][0] is not None)
    assert outbox(second, "attempts, last_error")[0] == (2, None)
    assert len(sink.requests) == 1


def test_a_server_killed_in_the_middle_of_a_delivery_retries_after_the_lease(make_server, sink, tmp_path):
    db = tmp_path / "killed.db"
    sink.plan = [(200, float("inf"))]
    first = make_server(db=db, ALERT_WEBHOOK_URL=sink.url, ALERT_BACKOFF_MS="50", ALERT_TIMEOUT_MS="1000", ALERT_RETRY_ATTEMPTS="3")
    deliver(first, failure("FAILED", reason_code="X"))
    assert sink.wait_for(1)
    first.stop(signal.SIGKILL)
    sink.release.set()
    assert outbox(first, "attempts, sent_at")[0] == (1, None)
    second = make_server(db=db, ALERT_WEBHOOK_URL=sink.url, ALERT_BACKOFF_MS="50", ALERT_TIMEOUT_MS="1000", ALERT_RETRY_ATTEMPTS="3")
    assert wait_until(lambda: outbox(second, "sent_at")[0][0] is not None, 15)
    assert outbox(second, "attempts")[0] == (2,)
    assert len(sink.requests) == 2


def test_a_stop_signal_in_the_middle_of_a_delivery_ends_the_process_quickly_and_keeps_the_row(make_server, sink, tmp_path):
    db = tmp_path / "stopped.db"
    sink.plan = [(200, float("inf"))]
    first = make_server(db=db, ALERT_WEBHOOK_URL=sink.url, ALERT_BACKOFF_MS="50", ALERT_TIMEOUT_MS="30000", ALERT_RETRY_ATTEMPTS="3")
    deliver(first, failure("FAILED", reason_code="X"))
    assert sink.wait_for(1)
    started = time.monotonic()
    first.stop(signal.SIGTERM)
    assert time.monotonic() - started < 8
    assert first.proc.returncode == 0 or (first.stack == "fastapi" and first.proc.returncode == -signal.SIGTERM)
    rows = outbox(first, "attempts, sent_at, failed_at")
    assert rows == [(1, None, None)]
    con = sqlite3.connect(db)
    assert con.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    con.close()
    sink.release.set()
    sink.plan = []
    con = sqlite3.connect(db)
    con.execute("UPDATE outbox SET next_attempt_at = '2000-01-01T00:00:00.000Z'")
    con.commit()
    con.close()
    second = make_server(db=db, ALERT_WEBHOOK_URL=sink.url, **FAST)
    assert wait_until(lambda: outbox(second, "sent_at")[0][0] is not None, 15)


def test_two_processes_on_one_database_send_each_alert_once(make_server, sink):
    first = make_server(ALERT_WEBHOOK_URL=sink.url, **FAST)
    second = make_server(db=first.db, ALERT_WEBHOOK_URL=sink.url, **FAST)
    ids = [mid() for _ in range(12)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(lambda index: deliver([first, second][index % 2], failure("FAILED", message_id=ids[index], reason_code="X")), range(12)))
    assert sink.wait_for(12)
    time.sleep(1.0)
    assert len(sink.requests) == 12
    assert sorted(text.split("(")[1].split(")")[0] for text in sink.texts()) == sorted(ids)
    assert wait_until(lambda: all(row[0] == 1 for row in outbox(first, "attempts")))


def test_an_alert_worker_that_has_nothing_to_do_does_not_disturb_the_webhook_route(alerting, sink):
    for _ in range(20):
        assert deliver(alerting, message_event(mid(), "QUEUED", 0)).status_code == 200
    assert alerting.client.get("/healthz").status_code == 200
    assert sink.requests == []


def test_retention_leaves_the_alert_tables_alone(make_server, tmp_path):
    db = tmp_path / "retention.db"
    make_server(db=db).stop()
    old = (datetime.now(UTC) - timedelta(days=90)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    con = sqlite3.connect(db)
    con.execute("INSERT INTO outbox (event_id, kind, text, created_at, next_attempt_at, sent_at) VALUES ('old', 'failed', 'x', ?, ?, ?)", (old, old, old))
    con.execute("INSERT INTO resolved (item_id, resolved_at) VALUES ('message:old', ?)", (old,))
    con.commit()
    con.close()
    server = make_server(db=db, RETENTION_DAYS="1")
    assert server.sql("SELECT COUNT(*) FROM outbox") == [(1,)] and server.sql("SELECT COUNT(*) FROM resolved") == [(1,)]


def test_a_second_stack_can_continue_the_outbox_of_the_first(srv, workdir, sink):
    for other in ("express", "fastapi", "gin"):
        if other == srv.stack:
            continue
        slow = {"ALERT_BACKOFF_MS": "3600000", "ALERT_TIMEOUT_MS": "300", "ALERT_RETRY_ATTEMPTS": "5"}
        first = start_server(srv.stack, workdir, ALERT_WEBHOOK_URL="http://127.0.0.1:9/hook", **slow)
        deliver(first, failure("FAILED", reason_code="X"))
        assert wait_until(lambda: outbox(first, "attempts")[0][0] >= 1)
        first.stop()
        sink.requests.clear()
        con = sqlite3.connect(first.db)
        con.execute("UPDATE outbox SET next_attempt_at = '2000-01-01T00:00:00.000Z'")
        con.commit()
        con.close()
        partner = start_server(other, workdir, first.db, ALERT_WEBHOOK_URL=sink.url, **FAST)
        try:
            assert sink.wait_for(1) and wait_until(lambda: outbox(partner, "sent_at")[0][0] is not None)
        finally:
            partner.stop()
