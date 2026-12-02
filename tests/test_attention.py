import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import pytest

from alert_sink import AlertSink, mid, reply_event, wait_until
from conftest import ADMIN, admin, deliver, envelope, message_event, raw_request

ITEM_KEYS = {"id", "kind", "messageId", "status", "channel", "reasonCode", "reason", "phone", "text", "at"}
ISO_MS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


@pytest.fixture
def server(make_server):
    return make_server()


def attention(server, **params) -> dict:
    response = admin(server, "/api/attention", **params)
    assert response.status_code == 200, response.text
    return response.json()


def ids(server, **params) -> list[str]:
    return [item["id"] for item in attention(server, **params)["items"]]


def resolve(server, item_id: str, token: str | None = ADMIN, encoded: bool = True):
    path = f"/api/attention/{quote(item_id, safe='') if encoded else item_id}/resolve"
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    status, response_headers, body = raw_request(server, "POST", path, headers, b"")
    return status, json.loads(body)


def fail(server, status="FAILED", message_id=None, offset=5, channel="sms", **extra) -> str:
    message_id = message_id or mid()
    extra.setdefault("reason_code", "DELIVERY_003")
    extra.setdefault("reason", "No sender number is active.")
    assert deliver(server, message_event(message_id, status, offset, channel, **extra)).status_code == 200
    return message_id


def reply(server, text, **extra) -> str:
    document = reply_event(text, **extra)
    assert deliver(server, document).status_code == 200
    return document["payload"]["message_id"]


# ---------------------------------------------------------------------------
# The list
# ---------------------------------------------------------------------------


def test_an_empty_receiver_has_nothing_that_needs_attention(server):
    assert attention(server) == {"items": [], "total": 0, "outbox": {"enabled": False, "pending": 0, "sent": 0, "failed": 0, "lastError": None}}


def test_failed_blocked_and_filtered_messages_are_listed_with_their_reason(server):
    failed = fail(server, "FAILED", offset=1)
    blocked = fail(server, "BLOCKED", offset=2, reason_code="BUSINESS_003", reason="The balance is too low.")
    filtered = fail(server, "FILTERED", offset=3, reason_code="BUSINESS_004", reason="The recipient opted out.")
    body = attention(server)
    assert body["total"] == 3
    by_id = {item["id"]: item for item in body["items"]}
    assert set(by_id) == {f"message:{failed}", f"message:{blocked}", f"message:{filtered}"}
    item = by_id[f"message:{blocked}"]
    assert set(item) == ITEM_KEYS
    assert (item["kind"], item["messageId"], item["status"], item["channel"], item["reasonCode"], item["reason"], item["phone"], item["text"]) == ("message", blocked, "BLOCKED", "sms", "BUSINESS_003", "The balance is too low.", "+14155550100", None)
    assert ISO_MS.match(item["at"])


def test_messages_in_other_states_are_not_listed(server):
    for status in ("QUEUED", "ROUTED", "SENT", "DELIVERED", "READ", "SCHEDULED", "CANCELLED"):
        deliver(server, message_event(mid(), status, 1))
    assert attention(server)["total"] == 0


def test_a_message_that_recovers_leaves_the_list(server):
    message_id = fail(server, offset=2)
    assert ids(server) == [f"message:{message_id}"]
    deliver(server, message_event(message_id, "QUEUED", 3, "sent"))
    deliver(server, message_event(message_id, "DELIVERED", 6, "sms"))
    assert attention(server)["total"] == 0


def test_a_reroute_that_ends_delivered_is_not_listed(server):
    message_id = mid()
    for status, offset, channel, extra in [("ROUTED", 1, "whatsapp", {}), ("FAILED", 2, "whatsapp", {"reason_code": "DELIVERY_010", "reason": "x"}), ("QUEUED", 3, "sent", {}), ("ROUTED", 4, "sms", {}), ("DELIVERED", 5, "sms", {})]:
        deliver(server, message_event(message_id, status, offset, channel, **extra))
    assert attention(server)["items"] == []


def test_the_phone_comes_from_the_newest_event_that_carries_one(server):
    message_id = mid()
    deliver(server, message_event(message_id, "ROUTED", 1, "sms", outbound_number="+14155550111"))
    deliver(server, message_event(message_id, "FAILED", 2, "sms", outbound_number="+14155550122", reason_code="X"))
    deliver(server, message_event(message_id, "FAILED", 3, "sms", outbound_number=None, reason_code="X"))
    deliver(server, message_event(message_id, "FAILED", 4, "sms", outbound_number=5, reason_code="X"))
    item = attention(server)["items"][0]
    assert item["phone"] == "+14155550122"
    other = mid()
    deliver(server, message_event(other, "FAILED", 1, "sms", outbound_number=None, reason_code="X"))
    assert [i for i in attention(server)["items"] if i["messageId"] == other][0]["phone"] is None


def test_pseudo_channels_are_not_shown_as_a_channel_and_missing_reasons_are_null(server):
    message_id = mid()
    deliver(server, envelope("message", "message.blocked", {"message_id": message_id, "message_status": "BLOCKED", "channel": "sent", "outbound_number": "+14155550100"}))
    item = attention(server)["items"][0]
    assert (item["channel"], item["reasonCode"], item["reason"]) == (None, None, None)


def test_replies_that_are_not_keywords_are_listed_with_their_text_and_sender(server):
    question = reply(server, "Can I move my cleaning to Friday?")
    confirm = reply(server, "C")
    for keyword in ("STOP", "help", " Info ", "Unsubscribe", "quit"):
        reply(server, keyword)
    body = attention(server)
    assert body["total"] == 2
    by_id = {item["id"]: item for item in body["items"]}
    assert set(by_id) == {f"reply:{question}", f"reply:{confirm}"}
    item = by_id[f"reply:{question}"]
    assert set(item) == ITEM_KEYS
    assert (item["kind"], item["messageId"], item["status"], item["channel"], item["reasonCode"], item["reason"], item["phone"], item["text"]) == ("reply", question, None, "sms", None, None, "+14155550148", "Can I move my cleaning to Friday?")
    assert ISO_MS.match(item["at"])


def test_a_reply_without_text_is_listed_with_null_text(server):
    reply(server, None)
    assert attention(server)["items"][0]["text"] is None


def test_the_list_is_newest_first_across_messages_and_replies_with_the_id_as_tie_break(server):
    stamps = ["2026-12-01T10:00:00Z", "2026-12-01T12:00:00Z", "2026-12-01T11:00:00Z"]
    reply_ids = [reply(server, f"text {index}", received_at=stamp) for index, stamp in enumerate(stamps)]
    items = attention(server)["items"]
    assert [item["at"] for item in items] == ["2026-12-01T12:00:00.000Z", "2026-12-01T11:00:00.000Z", "2026-12-01T10:00:00.000Z"]
    assert items[0]["id"] == f"reply:{reply_ids[1]}"
    for _ in range(4):
        reply(server, "same time", received_at="2026-12-01T09:00:00Z")
    tied = [item for item in attention(server, limit=200)["items"] if item["at"] == "2026-12-01T09:00:00.000Z"]
    assert [item["id"] for item in tied] == sorted(item["id"] for item in tied)
    mixed = attention(server, limit=200)["items"]
    assert [item["at"] for item in mixed] == sorted((item["at"] for item in mixed), reverse=True)


def test_limit_cuts_the_list_but_total_counts_every_open_item(server):
    for _ in range(7):
        fail(server)
    for _ in range(6):
        reply(server, "Can you call me?")
    for limit in (1, 5, 13, 200):
        body = attention(server, limit=limit)
        assert len(body["items"]) == min(limit, 13) and body["total"] == 13
    top = attention(server, limit=5)["items"]
    assert top == attention(server, limit=200)["items"][:5]


def test_the_default_limit_is_fifty(server):
    for _ in range(55):
        fail(server)
    body = attention(server)
    assert len(body["items"]) == 50 and body["total"] == 55


@pytest.mark.parametrize("query", ["limit=0", "limit=201", "limit=-1", "limit=%2B5", "limit=", "limit=abc", "limit=5&limit=6", "limit=1e1"])
def test_bad_limits_answer_400(server, query):
    response = server.client.get(f"/api/attention?{query}", headers={"Authorization": f"Bearer {ADMIN}"})
    assert response.status_code == 400 and response.json()["code"] == "invalid_query"


def test_other_query_parameters_are_ignored(server):
    fail(server)
    assert attention(server, before="abc", field="x")["total"] == 1


def test_the_attention_list_does_not_depend_on_alerts_being_on(make_server):
    sink = AlertSink().start()
    try:
        on = make_server(ALERT_WEBHOOK_URL=sink.url, ALERT_BACKOFF_MS="50", ALERT_TIMEOUT_MS="300")
        off = make_server()
        for target in (on, off):
            fail(target)
            reply(target, "Can I move my cleaning?")
        assert attention(on)["total"] == attention(off)["total"] == 2
        assert attention(on)["outbox"]["enabled"] is True and attention(off)["outbox"]["enabled"] is False
    finally:
        sink.stop()


def test_the_outbox_counts_follow_the_alert_states(make_server):
    sink = AlertSink().start()
    try:
        server = make_server(ALERT_WEBHOOK_URL=sink.url, ALERT_BACKOFF_MS="3600000", ALERT_TIMEOUT_MS="300", ALERT_RETRY_ATTEMPTS="2")
        sink.plan = [(200, 0.0), (500, 0.0)]
        fail(server, offset=1)
        assert wait_until(lambda: attention(server)["outbox"]["sent"] == 1)
        fail(server, offset=2)
        assert wait_until(lambda: attention(server)["outbox"] == {"enabled": True, "pending": 1, "sent": 1, "failed": 0, "lastError": "HTTP 500"})
        server.sql("UPDATE outbox SET next_attempt_at = '2000-01-01T00:00:00.000Z' WHERE sent_at IS NULL")
        sink.default = (503, 0.0)
        assert wait_until(lambda: attention(server)["outbox"] == {"enabled": True, "pending": 0, "sent": 1, "failed": 1, "lastError": "HTTP 503"})
    finally:
        sink.stop()


# ---------------------------------------------------------------------------
# Access and routing
# ---------------------------------------------------------------------------


def test_the_attention_routes_need_the_token_and_use_the_usual_error_shapes(server):
    assert server.client.get("/api/attention").json()["code"] == "unauthorized"
    assert admin(server, "/api/attention", token="wrong").status_code == 401
    status, body = resolve(server, "message:x", token=None)
    assert status == 401 and body["code"] == "unauthorized"
    status, body = resolve(server, "message:x", token="wrong")
    assert status == 401


def test_the_attention_routes_answer_with_no_store_and_security_headers(server):
    for response in (admin(server, "/api/attention"), server.client.get("/api/attention")):
        assert response.headers["cache-control"] == "no-store" and response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["content-type"].startswith("application/json")
    assert admin(server, "/api/attention/nothing/resolve").headers["cache-control"] == "no-store"


def test_head_works_on_the_list_and_other_methods_are_refused(server):
    assert server.client.head("/api/attention", headers={"Authorization": f"Bearer {ADMIN}"}).status_code == 200
    for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
        response = server.client.request(method, "/api/attention")
        assert response.status_code == 405 and response.json()["code"] == "method_not_allowed", method
    for method in ("GET", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"):
        response = server.client.request(method, "/api/attention/message:abc/resolve")
        assert response.status_code == 405, method


@pytest.mark.parametrize("path", ["/api/attention/", "/api/Attention", "/api/attention/x", "/api/attention/x/resolve/", "/api/attention/x/Resolve", "/api/attention//resolve", "/api/attention/a/b/resolve"])
def test_near_miss_attention_paths_are_unknown(server, path):
    status, _, body = raw_request(server, "POST", path, {"Authorization": f"Bearer {ADMIN}"}, b"")
    assert status == 404 and json.loads(body)["code"] == "not_found", path


def test_the_disabled_admin_api_covers_the_new_routes(make_server):
    server = make_server(ADMIN_TOKEN="")
    assert server.client.get("/api/attention").json()["code"] == "admin_disabled"
    assert raw_request(server, "POST", "/api/attention/message:x/resolve", {"Authorization": "Bearer x"}, b"")[0] == 403


# ---------------------------------------------------------------------------
# Resolving
# ---------------------------------------------------------------------------


def test_resolving_a_failed_message_removes_it_and_lowers_the_total(server):
    first, second = fail(server, offset=1), fail(server, offset=2)
    status, body = resolve(server, f"message:{first}")
    assert status == 200 and set(body) == {"id", "resolvedAt"}
    assert body["id"] == f"message:{first}" and ISO_MS.match(body["resolvedAt"])
    after = attention(server)
    assert [item["id"] for item in after["items"]] == [f"message:{second}"] and after["total"] == 1
    assert server.sql("SELECT item_id FROM resolved") == [(f"message:{first}",)]


def test_resolving_a_reply_removes_it_for_good(server):
    message_id = reply(server, "Can I move my cleaning to Friday?")
    status, body = resolve(server, f"reply:{message_id}")
    assert status == 200 and body["id"] == f"reply:{message_id}"
    assert attention(server)["items"] == []
    reply(server, "Another question", message_id=message_id)
    assert attention(server)["items"] == []


def test_resolving_twice_is_allowed_and_keeps_the_item_resolved(server):
    message_id = fail(server)
    assert resolve(server, f"message:{message_id}")[0] == 200
    status, body = resolve(server, f"message:{message_id}")
    assert status == 200 and body["id"] == f"message:{message_id}"
    assert attention(server)["total"] == 0
    assert server.sql("SELECT COUNT(*) FROM resolved") == [(1,)]


def test_a_newer_failure_reopens_a_resolved_message(server):
    message_id = fail(server, offset=1)
    assert resolve(server, f"message:{message_id}")[0] == 200
    assert attention(server)["total"] == 0
    time.sleep(0.01)
    deliver(server, message_event(message_id, "QUEUED", 2, "sent"))
    deliver(server, message_event(message_id, "FAILED", 3, "sms", reason_code="DELIVERY_003", reason="Again."))
    items = attention(server)["items"]
    assert [item["id"] for item in items] == [f"message:{message_id}"] and items[0]["reason"] == "Again."
    assert resolve(server, f"message:{message_id}")[0] == 200
    assert attention(server)["total"] == 0


def test_an_event_that_changes_nothing_does_not_reopen_a_resolved_message(server):
    message_id = fail(server, offset=5)
    resolve(server, f"message:{message_id}")
    time.sleep(0.01)
    deliver(server, message_event(message_id, "QUEUED", 1, "sent"))
    assert attention(server)["total"] == 0


@pytest.mark.parametrize("make_id", ["delivered", "keyword", "unknown", "no prefix", "empty id", "other prefix", "wrong case", "reply id for a message", "message id for a reply"])
def test_only_open_candidates_can_be_resolved(server, make_id):
    delivered = mid()
    deliver(server, message_event(delivered, "DELIVERED", 1))
    keyword = reply(server, "STOP")
    failed = fail(server)
    answered = reply(server, "Can you call me?")
    target = {
        "delivered": f"message:{delivered}",
        "keyword": f"reply:{keyword}",
        "unknown": f"message:{mid()}",
        "no prefix": failed,
        "empty id": "message:",
        "other prefix": f"call:{failed}",
        "wrong case": f"Message:{failed}",
        "reply id for a message": f"reply:{failed}",
        "message id for a reply": f"message:{answered}",
    }[make_id]
    status, body = resolve(server, target)
    assert status == 404 and body["code"] == "not_found", target
    assert server.sql("SELECT COUNT(*) FROM resolved") == [(0,)]
    assert attention(server)["total"] == 2


def test_the_colon_in_the_id_may_be_sent_encoded_or_plain(server):
    first, second = fail(server, offset=1), fail(server, offset=2)
    assert resolve(server, f"message:{first}", encoded=True)[0] == 200
    assert resolve(server, f"message:{second}", encoded=False)[0] == 200
    assert attention(server)["total"] == 0


def test_a_request_body_on_resolve_is_ignored(server):
    message_id = fail(server)
    status, _, body = raw_request(server, "POST", f"/api/attention/message%3A{message_id}/resolve", {"Authorization": f"Bearer {ADMIN}", "Content-Type": "application/json"}, b'{"note": "called back", "resolvedAt": "2000-01-01T00:00:00.000Z"}')
    assert status == 200 and json.loads(body)["resolvedAt"] != "2000-01-01T00:00:00.000Z"
    status, _, _ = raw_request(server, "POST", f"/api/attention/message%3A{message_id}/resolve", {"Authorization": f"Bearer {ADMIN}"}, b"not json at all")
    assert status == 200


def test_hostile_ids_are_data_and_never_sql(server):
    fail(server)
    for text in ("message:' OR '1'='1", "message:'; DROP TABLE resolved;--", "reply:%", "message:\u00e9\u2615", "message:" + "x" * 5000):
        status, _, body = raw_request(server, "POST", f"/api/attention/{quote(text, safe='')}/resolve", {"Authorization": f"Bearer {ADMIN}"}, b"")
        assert status in (404, 414, 431), (text[:20], status)
    assert server.sql("SELECT COUNT(*) FROM sqlite_master WHERE name IN ('resolved', 'outbox')") == [(2,)]
    assert attention(server)["total"] == 1


def test_a_message_id_with_odd_characters_can_still_be_resolved(server):
    odd = "Maple Street #1 \u00e9?x=1&y"
    fail(server, message_id=odd)
    assert ids(server) == [f"message:{odd}"]
    status, body = resolve(server, f"message:{odd}")
    assert status == 200 and body["id"] == f"message:{odd}"
    assert attention(server)["total"] == 0


def test_resolving_works_in_parallel_and_leaves_one_row_per_item(server):
    message_id = fail(server)
    with ThreadPoolExecutor(max_workers=8) as pool:
        statuses = list(pool.map(lambda _: resolve(server, f"message:{message_id}")[0], range(16)))
    assert statuses == [200] * 16
    assert server.sql("SELECT COUNT(*) FROM resolved") == [(1,)]


def test_resolved_rows_survive_a_restart(make_server, tmp_path):
    db = tmp_path / "attention.db"
    first = make_server(db=db)
    message_id = fail(first)
    answered = reply(first, "Can you call me?")
    other = fail(first)
    resolve(first, f"message:{message_id}")
    resolve(first, f"reply:{answered}")
    first.stop()
    second = make_server(db=db)
    assert [item["id"] for item in attention(second)["items"]] == [f"message:{other}"]


def test_the_stats_and_the_other_lists_are_unchanged_by_resolving(server):
    message_id = fail(server)
    before = admin(server, "/api/stats").json()
    resolve(server, f"message:{message_id}")
    assert admin(server, "/api/stats").json() == before
    assert admin(server, f"/api/messages/{message_id}").json()["message"]["status"] == "FAILED"
