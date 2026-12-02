import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest

from alert_sink import mid
from conftest import ADMIN, OTHER_SECRET, SECRET, admin, deliver, message_event, now_ts, raw_request, sign

ISO_MS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
KEYS = {"at", "code", "status", "check", "version", "headers", "bodyBytes", "skewSeconds"}
CHECKS = {"secret_not_configured": "secret", "payload_too_large": "size", "missing_headers": "headers", "invalid_timestamp": "timestamp", "timestamp_out_of_range": "timestamp", "signature_mismatch": "signature", "invalid_payload": "payload", "processing_failed": "processing"}


@pytest.fixture
def server(make_server):
    return make_server()


def refused(server) -> list[dict]:
    response = admin(server, "/api/refused")
    assert response.status_code == 200, response.text
    assert list(response.json()) == ["refused"]
    return response.json()["refused"]


def post(server, body: bytes, *, wid=None, ts=None, signature=None, headers=None):
    event_id = wid or mid()
    stamp = ts if ts is not None else str(now_ts())
    sent = {"webhook-id": event_id, "webhook-timestamp": stamp, "webhook-signature": signature or sign(event_id, stamp, body), "Content-Type": "application/json"}
    sent.update(headers or {})
    return server.client.post("/webhooks/sent", content=body, headers=sent)


GOOD = json.dumps(message_event(mid(), "QUEUED", 0)).encode()


def test_a_fresh_receiver_has_refused_nothing(server):
    assert refused(server) == []


def test_each_refusal_code_is_recorded_with_its_check_status_and_version(server, make_server):
    post(server, GOOD, signature="v1,AAAA")
    post(server, GOOD, ts="12.5")
    post(server, GOOD, ts=str(now_ts() - 1000))
    server.client.post("/webhooks/sent", content=GOOD, headers={"Content-Type": "application/json"})
    post(server, b"not json")
    server.client.post("/webhooks/sent", content=b"x" * 1_100_000, headers={"webhook-id": "a", "webhook-timestamp": "1", "webhook-signature": "v1,x"})
    server.sql("CREATE TRIGGER boom BEFORE INSERT ON messages BEGIN SELECT RAISE(ABORT, 'boom'); END")
    try:
        assert post(server, GOOD).status_code == 500
    finally:
        server.sql("DROP TRIGGER boom")
    entries = refused(server)
    assert [e["code"] for e in entries] == ["processing_failed", "payload_too_large", "invalid_payload", "missing_headers", "timestamp_out_of_range", "invalid_timestamp", "signature_mismatch"]
    for entry in entries:
        assert set(entry) == KEYS, entry
        assert entry["check"] == CHECKS[entry["code"]]
        assert ISO_MS.match(entry["at"])
        assert entry["version"] in (1, 2)
    assert [e["status"] for e in entries] == [500, 413, 400, 400, 401, 400, 401]
    other = make_server(SENT_DM_WEBHOOK_SECRET="")
    other.client.post("/webhooks/sent", content=GOOD, headers={"webhook-id": "a", "Content-Type": "application/json"})
    (entry,) = refused(other)
    assert (entry["code"], entry["status"], entry["check"], entry["bodyBytes"], entry["version"]) == ("secret_not_configured", 503, "secret", None, 2)


def test_nothing_else_is_recorded(server):
    assert post(server, GOOD).status_code == 200
    event_id = mid()
    post(server, GOOD, wid=event_id)
    assert post(server, GOOD, wid=event_id).json()["result"] == "duplicate"
    assert server.client.get("/webhooks/sent").status_code == 405
    assert server.client.put("/webhooks/sent").status_code == 405
    assert server.client.get("/nope").status_code == 404
    assert admin(server, "/api/events", limit=0).status_code == 400
    assert server.client.get("/api/stats").status_code == 401
    assert refused(server) == []


def test_the_newest_refusal_comes_first_and_times_never_go_backwards(server):
    for index in range(5):
        post(server, GOOD, ts=str(now_ts() - 1000 - index))
        time.sleep(0.005)
    entries = refused(server)
    assert [e["skewSeconds"] // 1000 for e in entries] == [1] * 5
    assert [e["skewSeconds"] for e in entries][0] - 1000 in range(3, 12)
    assert [e["at"] for e in entries] == sorted((e["at"] for e in entries), reverse=True)
    assert abs((datetime.now(UTC) - datetime.fromisoformat(entries[0]["at"].replace("Z", "+00:00"))).total_seconds()) < 60


def test_the_buffer_keeps_the_last_fifty_and_drops_the_oldest(server):
    for index in range(60):
        post(server, GOOD, ts=str(now_ts() - 10_000 - index))
    entries = refused(server)
    assert len(entries) == 50
    skews = [e["skewSeconds"] for e in entries]
    assert skews[0] in range(10_059, 10_064) and skews[-1] in range(10_010, 10_014), (skews[0], skews[-1])
    assert skews == sorted(skews, reverse=True)
    post(server, GOOD, signature="v1,AAAA")
    entries = refused(server)
    assert len(entries) == 50 and entries[0]["code"] == "signature_mismatch" and entries[-1]["skewSeconds"] in range(10_011, 10_016)


def test_parallel_refusals_are_all_counted_up_to_the_bound(server):
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _: post(server, GOOD, signature="v1,AAAA"), range(30)))
    assert len(refused(server)) == 30
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _: post(server, GOOD, signature="v1,AAAA"), range(40)))
    assert len(refused(server)) == 50


def test_the_buffer_is_in_memory_and_empty_after_a_restart(make_server, tmp_path):
    db = tmp_path / "refused.db"
    first = make_server(db=db)
    post(first, GOOD, signature="v1,AAAA")
    assert len(refused(first)) == 1
    first.stop()
    assert refused(make_server(db=db)) == []


def test_header_names_are_listed_without_values_and_only_from_the_known_set(server):
    event_id, ts = mid(), str(now_ts())
    sent = {"webhook-id": event_id, "webhook-timestamp": ts, "webhook-signature": "v1,SECRETLOOKINGVALUE", "X-Webhook-Attempt": "1", "Content-Type": "application/json", "Authorization": "Bearer should-not-appear", "Cookie": "session=abc", "X-Custom": "1", "User-Agent": "tester"}
    server.client.post("/webhooks/sent", content=GOOD, headers=sent)
    (entry,) = refused(server)
    assert entry["headers"] == ["content-length", "content-type", "webhook-id", "webhook-signature", "webhook-timestamp", "x-webhook-attempt"]
    assert entry["version"] == 2 and entry["bodyBytes"] == len(GOOD)
    text = admin(server, "/api/refused").text
    for forbidden in ("SECRETLOOKINGVALUE", "should-not-appear", "session=abc", "tester", event_id, ts, SECRET, OTHER_SECRET, GOOD.decode()[:40]):
        assert forbidden not in text, forbidden


def test_the_header_list_shows_what_a_proxy_removed(server):
    server.client.post("/webhooks/sent", content=GOOD, headers={"webhook-id": mid(), "webhook-timestamp": str(now_ts()), "Content-Type": "application/json"})
    server.client.post("/webhooks/sent", content=GOOD, headers={"X-Webhook-ID": "cfg", "X-Webhook-Event-ID": "e", "X-Webhook-Timestamp": str(now_ts())})
    server.client.post("/webhooks/sent", content=b"")
    bare, version_one, version_two = refused(server)
    assert (version_two["code"], version_two["version"], version_two["headers"]) == ("missing_headers", 2, ["content-length", "content-type", "webhook-id", "webhook-timestamp"])
    assert (version_one["version"], version_one["headers"]) == (1, ["content-length", "x-webhook-event-id", "x-webhook-id", "x-webhook-timestamp"])
    assert bare["version"] == 1 and bare["bodyBytes"] == 0 and set(bare["headers"]) <= {"content-length"}


def test_transfer_and_content_encoding_headers_are_named(server):
    def chunks():
        yield GOOD[:10]
        yield GOOD[10:]

    server.client.post("/webhooks/sent", content=chunks(), headers={"webhook-id": mid(), "webhook-timestamp": str(now_ts()), "webhook-signature": "v1,AAAA", "Content-Encoding": "gzip"})
    (entry,) = refused(server)
    assert entry["headers"] == ["content-encoding", "transfer-encoding", "webhook-id", "webhook-signature", "webhook-timestamp"]


def test_body_bytes_are_the_length_of_what_was_read(server):
    body = b'{"field": "caf\xc3\xa9"}  '
    post(server, body, signature="v1,AAAA")
    post(server, b"", signature="v1,AAAA")
    big = b" " * 1_048_576
    post(server, big, signature="v1,AAAA")
    entries = refused(server)
    assert [e["bodyBytes"] for e in entries] == [1_048_576, 0, len(body)]
    huge = post(server, b" " * 1_048_577, signature="v1,AAAA")
    assert huge.status_code == 413
    assert refused(server)[0]["bodyBytes"] is None and refused(server)[0]["code"] == "payload_too_large"


@pytest.mark.parametrize(
    "stamp,expected",
    [
        (lambda n: str(n - 500), 500),
        (lambda n: str(n + 500), -500),
        (lambda n: str(n - 3600), 3600),
        (lambda n: str(n - 1), None),
        (lambda n: "0", None),
        (lambda n: "-5", None),
        (lambda n: "000" + str(n - 700), 700),
        (lambda n: "12.5", "null"),
        (lambda n: "abc", "null"),
        (lambda n: "+5", "null"),
        (lambda n: "1e3", "null"),
        (lambda n: "9" * 30, "null"),
        (lambda n: "1000000000001", "null"),
        (lambda n: "-1000000000001", "null"),
    ],
)
def test_clock_skew_is_the_receiver_time_minus_the_sent_timestamp(server, stamp, expected):
    now = now_ts()
    value = stamp(now)
    post(server, GOOD, ts=value, signature="v1,AAAA")
    (entry,) = refused(server)
    if expected == "null":
        assert entry["skewSeconds"] is None
    elif expected is None:
        assert abs(entry["skewSeconds"] - (now - int(value))) <= 3
    else:
        assert abs(entry["skewSeconds"] - expected) <= 3


def test_the_skew_is_null_when_the_timestamp_header_is_missing_and_follows_the_right_version(server):
    server.client.post("/webhooks/sent", content=GOOD, headers={"webhook-id": "a", "webhook-signature": "v1,x"})
    now = now_ts()
    server.client.post("/webhooks/sent", content=GOOD, headers={"X-Webhook-ID": "c", "X-Webhook-Event-ID": "e", "X-Webhook-Timestamp": str(now - 200), "X-Webhook-Signature": "v1,x"})
    server.client.post("/webhooks/sent", content=GOOD, headers={"webhook-id": "a", "webhook-timestamp": str(now - 200), "X-Webhook-Timestamp": "1", "webhook-signature": "v1,x"})
    newest, middle, oldest = refused(server)
    assert abs(newest["skewSeconds"] - 200) <= 3 and newest["version"] == 2
    assert abs(middle["skewSeconds"] - 200) <= 3 and middle["version"] == 1 and middle["code"] == "signature_mismatch"
    assert oldest["skewSeconds"] is None and oldest["code"] == "missing_headers"


def test_a_wrong_secret_and_a_tampered_body_are_both_signature_mismatches(server):
    post(server, GOOD, signature=sign("x", str(now_ts()), GOOD, OTHER_SECRET))
    event_id, ts = mid(), str(now_ts())
    post(server, GOOD + b" ", wid=event_id, ts=ts, signature=sign(event_id, ts, GOOD))
    assert [e["code"] for e in refused(server)] == ["signature_mismatch"] * 2


def test_the_refused_route_follows_the_admin_rules(server):
    assert server.client.get("/api/refused").json()["code"] == "unauthorized"
    assert admin(server, "/api/refused", token="wrong").status_code == 401
    response = admin(server, "/api/refused", limit="x", other="1")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store" and response.headers["x-content-type-options"] == "nosniff"
    assert server.client.head("/api/refused", headers={"Authorization": f"Bearer {ADMIN}"}).status_code == 200
    for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
        assert server.client.request(method, "/api/refused").status_code == 405, method
    for path in ("/api/refused/", "/api/Refused", "/api/refused/x"):
        assert raw_request(server, "GET", path, {"Authorization": f"Bearer {ADMIN}"})[0] == 404, path


def test_the_disabled_admin_api_covers_the_refused_route(make_server):
    server = make_server(ADMIN_TOKEN="")
    response = server.client.get("/api/refused", headers={"Authorization": "Bearer x"})
    assert response.status_code == 403 and response.json()["code"] == "admin_disabled"


def test_refusals_do_not_change_the_stored_data(server):
    before = admin(server, "/api/stats").json()
    for _ in range(5):
        post(server, GOOD, signature="v1,AAAA")
    assert admin(server, "/api/stats").json() == before
    assert deliver(server, message_event(mid(), "QUEUED", 0)).status_code == 200
    assert len(refused(server)) == 5
