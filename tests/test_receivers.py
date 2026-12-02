import json
import re
import sqlite3
import uuid
from datetime import UTC, datetime
from concurrent.futures import ThreadPoolExecutor

from conftest import (
    ADMIN,
    OTHER_SECRET,
    SECRET,
    admin,
    deliver,
    envelope,
    iso,
    message_event,
    now_ts,
    sign,
)

ISO_MS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


def mid() -> str:
    return str(uuid.uuid4())


def message(srv, message_id: str) -> dict:
    response = admin(srv, f"/api/messages/{message_id}")
    assert response.status_code == 200, response.text
    return response.json()["message"]


def test_health_root_and_headers(srv):
    health = srv.client.get("/healthz")
    assert health.status_code == 200 and health.json() == {"ok": True}
    assert health.headers["x-content-type-options"] == "nosniff"
    root = srv.client.get("/")
    assert root.status_code == 200 and root.json() == {"service": "webhook-receiver", "stack": srv.stack}
    assert admin(srv, "/api/stats").headers["cache-control"] == "no-store"


def test_unknown_paths_and_wrong_methods_are_json(srv):
    missing = srv.client.get("/nope")
    assert missing.status_code == 404 and missing.json()["code"] == "not_found"
    assert srv.client.get("/webhooks/sent").status_code == 405
    assert srv.client.get("/webhooks/sent").json()["code"] == "method_not_allowed"
    assert srv.client.post("/api/events", headers={"Authorization": f"Bearer {ADMIN}"}).status_code == 405


def test_missing_secret_answers_503_before_anything_else(make_server):
    server = make_server(SENT_DM_WEBHOOK_SECRET="")
    response = deliver(server, message_event(mid(), "QUEUED", 0))
    assert response.status_code == 503 and response.json()["code"] == "secret_not_configured"
    assert deliver(server, b"x" * 1_500_000).status_code == 503


def test_missing_headers_are_refused(srv):
    document = message_event(mid(), "QUEUED", 0)
    for name in ("webhook-id", "webhook-timestamp", "webhook-signature"):
        response = deliver(srv, document, drop=(name,))
        assert response.status_code == 400 and response.json()["code"] == "missing_headers", name
    for name in ("X-Webhook-ID", "X-Webhook-Event-ID", "X-Webhook-Timestamp", "X-Webhook-Signature"):
        response = deliver(srv, document, version=1, drop=(name,))
        assert response.status_code == 400 and response.json()["code"] == "missing_headers", name


def test_timestamp_rules(srv):
    document = message_event(mid(), "QUEUED", 0)
    assert deliver(srv, document, timestamp=now_ts() - 301).json()["code"] == "timestamp_out_of_range"
    assert deliver(srv, document, timestamp=now_ts() + 301).status_code == 401
    assert deliver(srv, document, timestamp=now_ts() - 290).status_code == 200
    bad = deliver(srv, document, headers={"webhook-timestamp": "yesterday"})
    assert bad.status_code == 400 and bad.json()["code"] == "invalid_timestamp"
    assert deliver(srv, document, headers={"webhook-timestamp": "17.5"}).json()["code"] == "invalid_timestamp"


def test_bad_signatures_are_refused_and_nothing_is_stored(srv):
    document = message_event(mid(), "QUEUED", 0)
    event_id = mid()
    ts = now_ts()
    body = json.dumps(document).encode()
    wrong_secret = deliver(srv, document, event_id, secret=OTHER_SECRET)
    assert wrong_secret.status_code == 401 and wrong_secret.json()["code"] == "signature_mismatch"
    tampered = deliver(srv, document, event_id, signature=sign(event_id, ts, body + b" "))
    assert tampered.status_code == 401
    other_id = deliver(srv, document, event_id, signature=sign("another-id", ts, body))
    assert other_id.status_code == 401
    garbage = deliver(srv, document, event_id, signature="v1,not-base64!!")
    assert garbage.status_code == 401
    unversioned = deliver(srv, document, event_id, signature=sign(event_id, ts, body)[3:])
    assert unversioned.status_code == 401
    assert srv.sql("SELECT COUNT(*) FROM events WHERE id = ?", (event_id,)) == [(0,)]


def test_a_valid_delivery_is_stored_and_listed(srv):
    message_id = mid()
    event_id = mid()
    response = deliver(srv, message_event(message_id, "DELIVERED", 5), event_id)
    assert response.status_code == 200
    assert response.json() == {"result": "processed", "eventId": event_id}
    listed = admin(srv, "/api/events", messageId=message_id).json()["events"]
    assert len(listed) == 1
    event = listed[0]
    assert event["id"] == event_id and event["field"] == "message" and event["event"] == "message.delivered"
    assert event["messageId"] == message_id and event["signatureVersion"] == 2
    assert ISO_MS.match(event["timestamp"]) and ISO_MS.match(event["receivedAt"])
    assert event["payload"]["message_status"] == "DELIVERED"
    row = srv.sql("SELECT body FROM events WHERE id = ?", (event_id,))[0][0]
    assert json.loads(row)["payload"]["message_id"] == message_id


def test_duplicate_deliveries_are_stored_once(srv):
    event_id = mid()
    document = message_event(mid(), "SENT", 3)
    first = deliver(srv, document, event_id)
    second = deliver(srv, document, event_id, timestamp=now_ts() - 5)
    assert first.json()["result"] == "processed"
    assert second.status_code == 200 and second.json() == {"result": "duplicate", "eventId": event_id}
    assert srv.sql("SELECT COUNT(*) FROM events WHERE id = ?", (event_id,)) == [(1,)]


def test_concurrent_duplicates_are_processed_exactly_once(srv):
    event_id = mid()
    document = message_event(mid(), "SENT", 3)
    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(lambda _: deliver(srv, document, event_id), range(16)))
    assert all(r.status_code == 200 for r in results), [r.text for r in results]
    assert sorted(r.json()["result"] for r in results).count("processed") == 1
    assert srv.sql("SELECT COUNT(*) FROM events WHERE id = ?", (event_id,)) == [(1,)]


def test_rotation_accepts_any_matching_signature(srv):
    document = message_event(mid(), "QUEUED", 0)
    event_id = mid()
    ts = now_ts()
    body = json.dumps(document).encode()
    old_first = f"{sign(event_id, ts, body, OTHER_SECRET)} {sign(event_id, ts, body)}"
    assert deliver(srv, document, event_id, timestamp=ts, signature=old_first).status_code == 200
    second_id = mid()
    new_first = f"{sign(second_id, ts, body)}  v1,AAAA"
    assert deliver(srv, document, second_id, timestamp=ts, signature=new_first).status_code == 200
    third_id = mid()
    neither = f"v1,AAAA {sign(third_id, ts, body, OTHER_SECRET)}"
    assert deliver(srv, document, third_id, timestamp=ts, signature=neither).status_code == 401


def test_version_one_headers_sign_the_config_id_and_dedupe_on_the_event_id(srv):
    event_id = mid()
    document = message_event(mid(), "SENT", 1)
    first = deliver(srv, document, event_id, version=1)
    assert first.status_code == 200 and first.json() == {"result": "processed", "eventId": event_id}
    again = deliver(srv, document, event_id, version=1, timestamp=now_ts() - 2)
    assert again.json()["result"] == "duplicate"
    event = admin(srv, "/api/events", messageId=document["payload"]["message_id"]).json()["events"][0]
    assert event["signatureVersion"] == 1
    assert deliver(srv, document, version=1, secret=OTHER_SECRET).status_code == 401


def test_the_signature_covers_the_raw_bytes(srv):
    payload = message_event(mid(), "QUEUED", 0, body="Caf\u00e9 order {\"a\":  1}")
    raw = ('{ "field" : "message",\n  "event": "message.queued",  "timestamp": "' + iso() + '",\n "payload": ' + json.dumps(payload["payload"], ensure_ascii=False) + ' }\n').encode()
    event_id = mid()
    ts = now_ts()
    assert deliver(srv, raw, event_id, timestamp=ts).status_code == 200
    reformatted = raw.replace(b"  ", b" ", 1)
    assert reformatted != raw
    assert deliver(srv, reformatted, mid(), timestamp=ts, signature=sign(event_id, ts, raw)).status_code == 401


def test_invalid_bodies_are_refused_after_the_signature_and_not_stored(srv):
    for body in (b"not json", b"[1, 2]", b'"text"', b"{}", b'{"field": 7}', b'{"field": "message", "payload": []}'):
        event_id = mid()
        response = deliver(srv, body, event_id)
        assert response.status_code == 400 and response.json()["code"] == "invalid_payload", body
        assert srv.sql("SELECT COUNT(*) FROM events WHERE id = ?", (event_id,)) == [(0,)]


def test_oversized_bodies_are_refused(srv):
    big = json.dumps(envelope("message", "message.queued", {"message_id": mid(), "message_status": "QUEUED", "pad": "x" * 1_100_000})).encode()
    response = deliver(srv, big)
    assert response.status_code == 413 and response.json()["code"] == "payload_too_large"
    ok = json.dumps(envelope("link", "link.clicked", {"record_id": "A1", "pad": "x" * 200_000})).encode()
    assert deliver(srv, ok).status_code == 200


def test_the_message_projection_follows_a_normal_delivery(srv):
    message_id = mid()
    for offset, status in enumerate(["QUEUED", "ROUTED", "SENT", "DELIVERED"]):
        assert deliver(srv, message_event(message_id, status, offset)).status_code == 200
    current = message(srv, message_id)
    assert current["status"] == "DELIVERED" and current["channel"] == "sms"
    assert current["templateName"] == "sent_Order_Shipped" and current["reasonCode"] is None
    assert ISO_MS.match(current["lastEventAt"]) and ISO_MS.match(current["updatedAt"])
    assert deliver(srv, message_event(message_id, "READ", 9)).status_code == 200
    assert message(srv, message_id)["status"] == "READ"


def test_out_of_order_and_late_events_never_move_a_message_back(srv):
    message_id = mid()
    deliver(srv, message_event(message_id, "SENT", 30))
    deliver(srv, message_event(message_id, "QUEUED", 10))
    assert message(srv, message_id)["status"] == "SENT"
    deliver(srv, message_event(message_id, "DELIVERED", 40))
    deliver(srv, message_event(message_id, "FAILED", 50, reason_code="DELIVERY_010", reason="late"))
    deliver(srv, message_event(message_id, "ROUTED", 60))
    delivered = message(srv, message_id)
    assert delivered["status"] == "DELIVERED" and delivered["reasonCode"] is None
    deliver(srv, message_event(message_id, "READ", 70))
    deliver(srv, message_event(message_id, "DELIVERED", 80))
    assert message(srv, message_id)["status"] == "READ"


def test_a_reroute_ends_as_delivered_on_the_second_channel(srv):
    message_id = mid()
    steps = [
        ("QUEUED", 0, "sent", {}),
        ("ROUTED", 1, "whatsapp", {}),
        ("FAILED", 2, "whatsapp", {"reason_code": "DELIVERY_010", "reason": "Not reachable on this channel"}),
        ("QUEUED", 3, "sent", {}),
        ("ROUTED", 4, "sms", {}),
        ("SENT", 5, "sms", {}),
    ]
    for status, offset, channel, extra in steps:
        deliver(srv, message_event(message_id, status, offset, channel, **extra))
        if status == "FAILED":
            failed = message(srv, message_id)
            assert failed["status"] == "FAILED" and failed["reasonCode"] == "DELIVERY_010" and failed["channel"] == "whatsapp"
    mid_flight = message(srv, message_id)
    assert mid_flight["status"] == "SENT" and mid_flight["channel"] == "sms" and mid_flight["reasonCode"] is None
    deliver(srv, message_event(message_id, "DELIVERED", 6, "sms"))
    final = message(srv, message_id)
    assert final["status"] == "DELIVERED" and final["channel"] == "sms" and final["reason"] is None
    events = admin(srv, f"/api/messages/{message_id}").json()["events"]
    assert [e["event"] for e in events][0] == "message.queued" and len(events) == 7
    assert [e["seq"] for e in events] == sorted(e["seq"] for e in events)


def test_the_pseudo_channels_do_not_replace_a_known_channel(srv):
    message_id = mid()
    deliver(srv, message_event(message_id, "ROUTED", 1, "whatsapp"))
    deliver(srv, message_event(message_id, "SENT", 2, "auto"))
    assert message(srv, message_id)["channel"] == "whatsapp"
    first = mid()
    deliver(srv, message_event(first, "QUEUED", 1, "sent"))
    assert message(srv, first)["channel"] is None


def test_same_instant_events_keep_the_higher_rank(srv):
    message_id = mid()
    deliver(srv, message_event(message_id, "SENT", 5))
    deliver(srv, message_event(message_id, "ROUTED", 5))
    assert message(srv, message_id)["status"] == "SENT"
    deliver(srv, message_event(message_id, "FAILED", 5, reason_code="DELIVERY_003", reason="No sender"))
    assert message(srv, message_id)["status"] == "FAILED"


def test_terminal_states_keep_their_reason_and_scheduled_at(srv):
    blocked = mid()
    deliver(srv, message_event(blocked, "BLOCKED", 1, "sent", reason_code="BUSINESS_003", reason="Balance too low"))
    state = message(srv, blocked)
    assert (state["status"], state["reasonCode"], state["reason"]) == ("BLOCKED", "BUSINESS_003", "Balance too low")
    held = mid()
    deliver(srv, message_event(held, "SCHEDULED", 1, "sent", scheduled_at="2026-12-01T14:00:00Z", schedule_reason="x"))
    deliver(srv, message_event(held, "SCHEDULED", 2, "sent", scheduled_at="2026-12-01T16:00:00Z", schedule_reason="y"))
    assert message(srv, held)["scheduledAt"] == "2026-12-01T16:00:00Z"
    deliver(srv, message_event(held, "CANCELLED", 3, "sent", scheduled_at="2026-12-01T16:00:00Z"))
    assert message(srv, held)["status"] == "CANCELLED"


def test_offset_timestamps_are_normalized_to_utc(srv):
    message_id = mid()
    document = message_event(message_id, "SENT", 0)
    document["timestamp"] = "2026-11-30T10:00:00-05:00"
    deliver(srv, document)
    assert message(srv, message_id)["lastEventAt"] == "2026-11-30T15:00:00.000Z"
    assert admin(srv, "/api/events", messageId=message_id).json()["events"][0]["timestamp"] == "2026-11-30T15:00:00.000Z"
    broken = message_event(mid(), "SENT", 0)
    broken["timestamp"] = "not a time"
    assert deliver(srv, broken).status_code == 200
    stored = admin(srv, "/api/events", messageId=broken["payload"]["message_id"]).json()["events"][0]
    assert ISO_MS.match(stored["timestamp"])
    parsed = datetime.fromisoformat(stored["timestamp"].replace("Z", "+00:00"))
    assert abs((datetime.now(UTC) - parsed).total_seconds()) < 60


def test_replies_are_stored_and_compliance_keywords_are_flagged(srv):
    cases = {"Where is my order?": False, " stop ": True, "HELP": True, "Unsubscribe": True, "stop it please": False, "Yes": False}
    ids = {}
    for text, keyword in cases.items():
        message_id = mid()
        ids[message_id] = (text, keyword)
        payload = {"message_id": message_id, "updated_at": iso(), "account_id": "a", "inbound_number": "+12125550148", "outbound_number": "+14155550100", "text": text, "channel": "sms", "received_at": iso()}
        assert deliver(srv, envelope("message", "message.received", payload)).status_code == 200
    replies = {r["messageId"]: r for r in admin(srv, "/api/replies", limit=200).json()["replies"]}
    for message_id, (text, keyword) in ids.items():
        reply = replies[message_id]
        assert reply["text"] == text and reply["complianceKeyword"] is keyword
        assert reply["from"] == "+12125550148" and reply["to"] == "+14155550100" and reply["channel"] == "sms"
    assert srv.sql("SELECT COUNT(*) FROM messages WHERE message_id IN (%s)" % ",".join("?" * len(ids)), tuple(ids)) == [(0,)]
    no_id = {"updated_at": iso(), "inbound_number": "+12125550148", "outbound_number": "+14155550100", "text": "hello", "channel": "sms"}
    assert deliver(srv, envelope("message", "message.received", no_id)).status_code == 200


def test_opt_outs_follow_the_newest_event(srv):
    phone = "+1305555" + str(uuid.uuid4().int)[:4]
    def opt(flag: bool, offset: float, source: str):
        payload = {"account_id": "a", "contact_id": "c", "from": phone, "to": "+14155550100", "opt_out": flag, "source": source, "channel": "sms", "text": "STOP", "message_id": mid()}
        return deliver(srv, envelope("contact", "contact.opt_out", payload, iso(offset)))
    assert opt(True, 10, "INBOUND_KEYWORD").status_code == 200
    assert opt(False, 5, "API").status_code == 200
    rows = {o["phone"]: o for o in admin(srv, "/api/opt-outs", limit=200).json()["optOuts"]}
    assert rows[phone]["optedOut"] is True and rows[phone]["source"] == "INBOUND_KEYWORD"
    assert opt(False, 20, "INBOUND_KEYWORD").status_code == 200
    rows = {o["phone"]: o for o in admin(srv, "/api/opt-outs", limit=200).json()["optOuts"]}
    assert rows[phone]["optedOut"] is False and rows[phone]["eventAt"].startswith("2026-11-30T15:00:20")


def test_other_event_families_are_stored_without_side_effects(srv):
    before_messages = srv.sql("SELECT COUNT(*) FROM messages")[0][0]
    template = envelope("templates", None, {"template_id": "t1", "template_name": "welcome", "status": "APPROVED", "channel": "whatsapp"})
    channel = envelope("channel", "channel.activated", {"channel": "sms", "status": "ACTIVE", "country": "US"})
    link = envelope("link", "link.clicked", {"message_id": mid(), "record_id": "A78B2BU0", "traffic_class": "likely_human"})
    call = envelope("call", "call.completed", {"call_id": "call_1", "duration_seconds": 42, "price": 0.0105})
    unknown = envelope("brand_new_family", "brand_new_family.happened", {"anything": True})
    ids = []
    for document in (template, channel, link, call, unknown):
        event_id = mid()
        ids.append(event_id)
        assert deliver(srv, document, event_id).status_code == 200
    assert srv.sql("SELECT COUNT(*) FROM messages")[0][0] == before_messages
    by_id = {e["id"]: e for e in admin(srv, "/api/events", limit=200).json()["events"]}
    assert by_id[ids[0]]["event"] is None and by_id[ids[0]]["messageId"] is None and by_id[ids[0]]["field"] == "templates"
    assert by_id[ids[2]]["messageId"] == link["payload"]["message_id"]
    assert by_id[ids[4]]["field"] == "brand_new_family"
    only = admin(srv, "/api/events", field="templates", limit=200).json()["events"]
    assert only and all(e["field"] == "templates" for e in only)


def test_a_missing_payload_object_is_stored_as_empty(srv):
    event_id = mid()
    assert deliver(srv, {"field": "call", "event": "call.initiated", "timestamp": iso()}, event_id).status_code == 200
    stored = [e for e in admin(srv, "/api/events", limit=200).json()["events"] if e["id"] == event_id][0]
    assert stored["payload"] == {}


def test_a_failure_while_processing_rolls_back_and_a_retry_succeeds(srv):
    message_id = mid()
    event_id = mid()
    srv.sql("CREATE TRIGGER IF NOT EXISTS boom BEFORE INSERT ON messages BEGIN SELECT RAISE(ABORT, 'boom'); END")
    try:
        failed = deliver(srv, message_event(message_id, "QUEUED", 0), event_id)
        assert failed.status_code == 500 and failed.json()["code"] == "processing_failed"
        assert srv.sql("SELECT COUNT(*) FROM events WHERE id = ?", (event_id,)) == [(0,)]
    finally:
        srv.sql("DROP TRIGGER IF EXISTS boom")
    retried = deliver(srv, message_event(message_id, "QUEUED", 0), event_id)
    assert retried.status_code == 200 and retried.json()["result"] == "processed"
    assert message(srv, message_id)["status"] == "QUEUED"
    assert deliver(srv, message_event(message_id, "QUEUED", 0), event_id).json()["result"] == "duplicate"


def test_admin_routes_need_the_token(srv, make_server):
    for path in ("/api/events", "/api/messages", "/api/replies", "/api/opt-outs", "/api/stats", "/api/messages/x"):
        none = admin(srv, path, token=None)
        assert none.status_code == 401 and none.json()["code"] == "unauthorized", path
        assert admin(srv, path, token="wrong").status_code == 401
        assert admin(srv, path, token=ADMIN + "x").status_code == 401
        assert srv.client.get(path, headers={"Authorization": ADMIN}).status_code == 401
    assert admin(srv, "/api/stats").status_code == 200
    disabled = make_server(ADMIN_TOKEN="")
    response = admin(disabled, "/api/stats", token="anything")
    assert response.status_code == 403 and response.json()["code"] == "admin_disabled"
    assert admin(disabled, "/api/stats", token=None).status_code == 403


def test_pagination_and_query_validation(srv):
    ids = []
    for index in range(5):
        event_id = mid()
        ids.append(event_id)
        deliver(srv, envelope("call", "call.initiated", {"call_id": f"page-{index}"}), event_id)
    page = admin(srv, "/api/events", limit=2, field="call").json()
    assert len(page["events"]) == 2 and page["nextBefore"] == page["events"][-1]["seq"]
    assert page["events"][0]["seq"] > page["events"][1]["seq"]
    seen = [e["seq"] for e in page["events"]]
    cursor = page["nextBefore"]
    while cursor:
        nxt = admin(srv, "/api/events", limit=2, field="call", before=cursor).json()
        assert all(e["seq"] < cursor for e in nxt["events"])
        seen += [e["seq"] for e in nxt["events"]]
        cursor = nxt["nextBefore"]
    assert seen == sorted(set(seen), reverse=True) and len(seen) >= 5
    for bad in ({"limit": 0}, {"limit": 201}, {"limit": "ten"}, {"before": "abc"}):
        response = admin(srv, "/api/events", **bad)
        assert response.status_code == 400 and response.json()["code"] == "invalid_query", bad
    assert len(admin(srv, "/api/events", limit=200).json()["events"]) <= 200
    assert admin(srv, "/api/messages", limit=0).status_code == 400
    assert admin(srv, "/api/messages/does-not-exist").status_code == 404
    assert admin(srv, "/api/messages/does-not-exist").json()["code"] == "not_found"


def test_stats_count_each_table(srv):
    deliver(srv, message_event(mid(), "QUEUED", 0))
    stats = admin(srv, "/api/stats").json()
    assert stats["events"] >= 1 and stats["messages"] >= 1 and stats["byField"]["message"] >= 1
    assert set(stats) == {"events", "messages", "replies", "optOuts", "byField"}
    assert stats["events"] == sum(stats["byField"].values())


def test_retention_prunes_old_events_only(make_server, tmp_path):
    db = tmp_path / "retention.db"
    first = make_server(db=db)
    recent = mid()
    assert deliver(first, message_event(mid(), "QUEUED", 0), recent).status_code == 200
    first.sql("INSERT INTO events (id, field, event, message_id, event_timestamp, received_at, signature_version, body) VALUES ('old-1', 'call', 'call.initiated', NULL, '2000-01-01T00:00:00.000Z', '2000-01-01T00:00:00.000Z', 2, '{}')")
    first.sql("INSERT INTO messages (message_id, status, last_event_at, updated_at) VALUES ('old-msg', 'SENT', '2000-01-01T00:00:00.000Z', '2000-01-01T00:00:00.000Z')")
    first.stop()
    keep = make_server(db=db, RETENTION_DAYS="0")
    assert keep.sql("SELECT COUNT(*) FROM events WHERE id = 'old-1'") == [(1,)]
    keep.stop()
    pruned = make_server(db=db, RETENTION_DAYS="30")
    assert pruned.sql("SELECT COUNT(*) FROM events WHERE id = 'old-1'") == [(0,)]
    assert pruned.sql("SELECT COUNT(*) FROM events WHERE id = ?", (recent,)) == [(1,)]
    assert pruned.sql("SELECT COUNT(*) FROM messages WHERE message_id = 'old-msg'") == [(1,)]


def test_the_database_uses_wal_and_the_documented_tables(srv):
    assert srv.sql("PRAGMA journal_mode")[0][0].lower() == "wal"
    tables = {row[0] for row in srv.sql("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"events", "messages", "replies", "opt_outs"} <= tables
    columns = {row[1] for row in srv.sql("PRAGMA table_info(events)")}
    assert columns == {"seq", "id", "field", "event", "message_id", "event_timestamp", "received_at", "signature_version", "body"}


def test_a_restart_keeps_the_data(make_server, tmp_path):
    db = tmp_path / "restart.db"
    first = make_server(db=db)
    message_id = mid()
    deliver(first, message_event(message_id, "DELIVERED", 1))
    first.stop()
    second = make_server(db=db)
    assert message(second, message_id)["status"] == "DELIVERED"
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM events").fetchone()[0] >= 1
