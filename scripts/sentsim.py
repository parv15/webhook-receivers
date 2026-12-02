"""Event builders, signing and sending shared by simulate.py, replay.py and seed_demo.py.

Standard library only, and written for Python 3.9 or newer.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import http.client
import json
import os
import re
import socket
import sys
import time
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

BUSINESS = "Maple Street Dental"
BUSINESS_NUMBER = "+18005550100"
ACCOUNT_ID = "7ba7b820-9dad-11d1-80b4-00c04fd430c8"
TEMPLATE_ID = "9ba7b840-9dad-11d1-80b4-00c04fd430c8"
TEMPLATE_NAME = "appointment_reminder"
PSEUDO_CHANNELS = ("sent", "auto")
ANSWER_LIMIT = 140
TIMEOUT_SECONDS = 15


class SimError(Exception):
    """A problem to report in one line. Code 2 means a bad argument and 1 means the run failed."""

    def __init__(self, message: str, code: int = 2) -> None:
        super().__init__(message)
        self.code = code


def execute(main: Callable[[], int]) -> None:
    try:
        sys.exit(main())
    except SimError as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(error.code)
    except KeyboardInterrupt:
        sys.exit(130)


def decode_secret(secret: str) -> bytes:
    text = secret.strip()
    if text.startswith("whsec_"):
        text = text[len("whsec_"):]
    try:
        key = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise SimError("The secret is not valid base64. Pass the whsec_ value of the webhook.") from None
    if not key:
        raise SimError("The secret is empty. Pass the whsec_ value of the webhook.")
    return key


def check_url(url: str) -> None:
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 - raises ValueError for a port that is not a number
    except ValueError:
        parts = urlsplit("")
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise SimError("The URL must start with http:// or https:// and name a host, for example http://localhost:8000/webhooks/sent.")


def check_phone(phone: str) -> str:
    if not re.fullmatch(r"\+[1-9][0-9]{6,14}", phone):
        raise SimError("The phone number must be in E.164 form, for example +14155550100.")
    return phone


def iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def sign(key: bytes, webhook_id: str, timestamp: int, body: bytes) -> str:
    digest = hmac.new(key, f"{webhook_id}.{timestamp}.".encode() + body, hashlib.sha256).digest()
    return "v1," + base64.b64encode(digest).decode()


def signed_headers(
    key: bytes, event_id: str, timestamp: int, body: bytes, legacy: bool, config_id: str, attempt: int = 1
) -> Dict[str, str]:
    """Version 2 headers by default. The legacy headers sign the webhook configuration id, not the event id."""
    headers = {"Content-Type": "application/json"}
    if legacy:
        headers.update(
            {
                "X-Webhook-ID": config_id,
                "X-Webhook-Event-ID": event_id,
                "X-Webhook-Timestamp": str(timestamp),
                "X-Webhook-Attempt": str(attempt),
                "X-Webhook-Signature": sign(key, config_id, timestamp, body),
            }
        )
    else:
        headers.update(
            {
                "webhook-id": event_id,
                "webhook-timestamp": str(timestamp),
                "webhook-signature": sign(key, event_id, timestamp, body),
            }
        )
    return headers


def post(url: str, headers: Dict[str, str], body: bytes) -> Tuple[int, str]:
    parts = urlsplit(url)
    connect = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    connection = connect(parts.hostname, parts.port, timeout=TIMEOUT_SECONDS)  # type: ignore[arg-type]
    target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    try:
        connection.request("POST", target, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, response.read().decode("utf-8", "replace")
    except socket.timeout:
        reason = "the request timed out"
    except ConnectionRefusedError:
        reason = "the connection was refused"
    except (OSError, http.client.HTTPException) as error:
        reason = getattr(error, "strerror", None) or type(error).__name__
    finally:
        connection.close()
    raise SimError(f"Could not reach {parts.netloc}: {reason}.", 1)


def short(text: str) -> str:
    try:
        text = json.dumps(json.loads(text))
    except ValueError:
        text = " ".join(text.split())
    return text if len(text) <= ANSWER_LIMIT else text[: ANSWER_LIMIT - 3] + "..."


@dataclass
class Delivery:
    """One signed POST. The envelope times come from the offset, so a scenario can be rendered at any moment."""

    label: str
    field: str
    event: str
    payload: Dict[str, Any]
    offset: int
    event_id: str
    time_keys: Tuple[str, ...] = ("updated_at",)
    expect: Tuple[str, ...] = ("processed",)
    expect_status: int = 200
    fault: Optional[str] = None
    attempt: int = 1

    def body(self, origin: datetime) -> bytes:
        at = origin + timedelta(seconds=self.offset)
        stamp = iso(at - timedelta(seconds=1))
        payload = {**{key: stamp for key in self.time_keys}, **self.payload}
        document = {"field": self.field, "event": self.event, "timestamp": iso(at), "payload": payload}
        return json.dumps(document, separators=(",", ":")).encode()

    def accepts(self, status: int, text: str) -> bool:
        try:
            answer = json.loads(text)
        except ValueError:
            return False
        key = "result" if status == 200 else "code"
        return status == self.expect_status and isinstance(answer, dict) and answer.get(key) in self.expect

    def wanted(self) -> str:
        return f"{self.expect_status} {'/'.join(self.expect)}"


def request_parts(
    delivery: Delivery, origin: datetime, key: bytes, legacy: bool, config_id: str, now: int
) -> Tuple[Dict[str, str], bytes]:
    body = delivery.body(origin)
    timestamp = now - 3600 if delivery.fault == "old-timestamp" else now
    signing_key = os.urandom(32) if delivery.fault == "wrong-secret" else key
    signed_body = body + b" " if delivery.fault == "bad-signature" else body
    headers = signed_headers(signing_key, delivery.event_id, timestamp, signed_body, legacy, config_id, delivery.attempt)
    if delivery.fault == "missing-headers":
        del headers["X-Webhook-Signature" if legacy else "webhook-signature"]
    return headers, body


def run(
    url: str,
    key: bytes,
    deliveries: List[Delivery],
    legacy: bool = False,
    delay: float = 0.0,
    write: Callable[[str], None] = lambda line: print(line, flush=True),
) -> int:
    """Posts every delivery, prints one line each and returns how many answers were not the expected ones."""
    now = int(time.time())
    origin = datetime.fromtimestamp(now - max(d.offset for d in deliveries), timezone.utc)
    config_id = str(uuid.uuid4())
    unexpected = 0
    for index, delivery in enumerate(deliveries):
        if index and delay:
            time.sleep(delay)
        headers, body = request_parts(delivery, origin, key, legacy, config_id, int(time.time()))
        status, text = post(url, headers, body)
        line = f"{delivery.label} -> {status} {short(text)}"
        if not delivery.accepts(status, text):
            unexpected += 1
            line += f"  (expected {delivery.wanted()})"
        write(line)
    return unexpected


class Ids:
    """Fresh UUIDs by default. With a seed the same run produces the same ids, so a second run is answered as a duplicate."""

    def __init__(self, seed: Optional[str] = None) -> None:
        self.seed = seed
        self.count = 0

    def new(self) -> str:
        self.count += 1
        if self.seed is None:
            return str(uuid.uuid4())
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"sent-webhook-simulator/{self.seed}/{self.count}"))


@dataclass
class Patient:
    first: str
    last: str
    phone: str
    time: str = "9:30 AM"

    @property
    def name(self) -> str:
        return f"{self.first} {self.last}"

    @property
    def reminder(self) -> str:
        return (
            f"Hi {self.first}, this is {BUSINESS}. Your cleaning is tomorrow at {self.time}. "
            "Reply C to confirm or R to reschedule."
        )


class Flow:
    """One patient's messages, collected as deliveries with rising event times."""

    def __init__(self, ids: Ids, patient: Patient, start: int = 0, prefix: bool = False) -> None:
        self.ids = ids
        self.patient = patient
        self.at = start
        self.prefix = f"{patient.name}: " if prefix else ""
        self.message_id = ids.new()
        self.deliveries: List[Delivery] = []

    def add(self, label: str, field: str, event: str, payload: Dict[str, Any], gap: int, **options: Any) -> None:
        self.at += gap
        self.deliveries.append(Delivery(self.prefix + label, field, event, payload, self.at, self.ids.new(), **options))

    def status(
        self,
        status: str,
        channel: str = "sent",
        code: Optional[str] = None,
        reason: Optional[str] = None,
        rendered: bool = False,
        gap: int = 1,
    ) -> "Flow":
        payload: Dict[str, Any] = {
            "account_id": ACCOUNT_ID,
            "message_id": self.message_id,
            "template_id": TEMPLATE_ID,
            "template_name": TEMPLATE_NAME,
            "outbound_number": self.patient.phone,
            "message_status": status,
            "channel": channel,
            "body": self.patient.reminder if rendered else None,
        }
        label = status.lower()
        if channel not in PSEUDO_CHANNELS:
            label += f" ({channel})"
        if code:
            payload["reason_code"] = code
            payload["reason"] = reason
            label += f" {code}"
        self.add(label, "message", f"message.{status.lower()}", payload, gap)
        return self

    def queued(self) -> "Flow":
        return self.status("QUEUED")

    def routed(self, channel: str) -> "Flow":
        return self.status("ROUTED", channel)

    def sent(self, channel: str) -> "Flow":
        return self.status("SENT", channel, rendered=True)

    def delivered(self, channel: str) -> "Flow":
        return self.status("DELIVERED", channel, rendered=True)

    def failed(self, channel: str, code: str, reason: str) -> "Flow":
        return self.status("FAILED", channel, code, reason, rendered=True)

    def reply(self, text: str, gap: int = 15) -> str:
        """Adds an inbound text and returns its message id."""
        inbound_id = self.ids.new()
        payload = {
            "message_id": inbound_id,
            "account_id": ACCOUNT_ID,
            "inbound_number": self.patient.phone,
            "outbound_number": BUSINESS_NUMBER,
            "text": text,
            "channel": "sms",
        }
        shown = text if len(text) <= 40 else text[:37] + "..."
        self.add(f'reply "{shown}"', "message", "message.received", payload, gap, time_keys=("updated_at", "received_at"))
        return inbound_id

    def opt_out(self, inbound_id: str) -> "Flow":
        payload = {
            "account_id": ACCOUNT_ID,
            "contact_id": self.ids.new(),
            "from": self.patient.phone,
            "to": BUSINESS_NUMBER,
            "opt_out": True,
            "source": "INBOUND_KEYWORD",
            "channel": "sms",
            "text": "STOP",
            "message_id": inbound_id,
            "template_id": TEMPLATE_ID,
        }
        self.add("opt_out", "contact", "contact.opt_out", payload, 1, time_keys=())
        return self

    def stop(self, gap: int = 15) -> "Flow":
        return self.opt_out(self.reply("STOP", gap))

    def run_delivery(self, channel: str) -> "Flow":
        return self.queued().routed(channel).sent(channel).delivered(channel)


NO_SENDER = "No sender number is active."
NO_WHATSAPP = "The recipient could not be reached on WhatsApp."
LOW_BALANCE = "The account balance is too low to send this message. Add funds to resume sending."
OPTED_OUT = "The recipient has opted out of messages from this account."


def delivered(ids: Ids, patient: Patient) -> List[Delivery]:
    return Flow(ids, patient).run_delivery("sms").deliveries


def reroute(ids: Ids, patient: Patient) -> List[Delivery]:
    flow = Flow(ids, patient).queued().routed("whatsapp").failed("whatsapp", "DELIVERY_010", NO_WHATSAPP)
    return flow.run_delivery("sms").deliveries


def failed(ids: Ids, patient: Patient) -> List[Delivery]:
    return Flow(ids, patient).queued().routed("sms").failed("sms", "DELIVERY_003", NO_SENDER).deliveries


def blocked(ids: Ids, patient: Patient) -> List[Delivery]:
    return Flow(ids, patient).queued().status("BLOCKED", code="BUSINESS_003", reason=LOW_BALANCE).deliveries


def filtered(ids: Ids, patient: Patient) -> List[Delivery]:
    return Flow(ids, patient).queued().status("FILTERED", code="BUSINESS_004", reason=OPTED_OUT).deliveries


def replying(text: str) -> Callable[[Ids, Patient], List[Delivery]]:
    def build(ids: Ids, patient: Patient) -> List[Delivery]:
        flow = Flow(ids, patient)
        flow.reply(text, gap=1)
        return flow.deliveries

    return build


def stop(ids: Ids, patient: Patient) -> List[Delivery]:
    return Flow(ids, patient).stop(gap=1).deliveries


MORNING = (
    Patient("Emily", "Carter", "+14155550100", "9:30 AM"),
    Patient("Marcus", "Reed", "+14155550101", "10:15 AM"),
    Patient("Hannah", "Cole", "+14155550102", "11:00 AM"),
    Patient("Daniel", "Okafor", "+14155550103", "1:45 PM"),
    Patient("Sofia", "Alvarez", "+14155550104", "3:30 PM"),
)
QUESTION = "Can I move my cleaning to Friday?"


def dental_reminder(ids: Ids, patient: Optional[Patient] = None, start: int = 0) -> List[Delivery]:
    """Reminders for five patients, one after another. The patient argument is not used."""
    emily, marcus, priya, daniel, sofia = MORNING
    deliveries: List[Delivery] = []

    def next_flow(who: Patient) -> Flow:
        return Flow(ids, who, deliveries[-1].offset + 5 if deliveries else start, prefix=True)

    flow = next_flow(emily).run_delivery("sms")
    flow.reply("C")
    deliveries += flow.deliveries
    flow = next_flow(marcus).run_delivery("sms")
    flow.reply(QUESTION)
    deliveries += flow.deliveries
    flow = next_flow(priya).queued().routed("whatsapp").failed("whatsapp", "DELIVERY_010", NO_WHATSAPP)
    deliveries += flow.run_delivery("sms").deliveries
    deliveries += next_flow(daniel).queued().routed("sms").failed("sms", "DELIVERY_003", NO_SENDER).deliveries
    flow = next_flow(sofia).run_delivery("sms")
    flow.stop()
    deliveries += flow.deliveries
    return deliveries


def refusing(fault: str, label: str, status: int, code: str) -> Callable[[Ids, Patient], List[Delivery]]:
    def build(ids: Ids, patient: Patient) -> List[Delivery]:
        delivery = Flow(ids, patient).queued().deliveries[0]
        return [replace(delivery, label=label, fault=fault, expect=(code,), expect_status=status)]

    return build


def duplicate(ids: Ids, patient: Patient) -> List[Delivery]:
    first = Flow(ids, patient).queued().deliveries[0]
    return [first, replace(first, label="queued again", expect=("duplicate",), attempt=2)]


@dataclass
class Scenario:
    description: str
    build: Callable[[Ids, Patient], List[Delivery]]


SCENARIOS: Dict[str, Scenario] = {
    "delivered": Scenario("A reminder that is queued, routed, sent and delivered by SMS.", delivered),
    "reroute": Scenario("A reminder that fails on WhatsApp with DELIVERY_010, is queued again and is delivered by SMS.", reroute),
    "failed": Scenario("A reminder that fails with DELIVERY_003 because no sender number is active.", failed),
    "blocked": Scenario("A reminder that is blocked with BUSINESS_003 because the balance is too low.", blocked),
    "filtered": Scenario("A reminder that is filtered with BUSINESS_004 because the patient opted out.", filtered),
    "reply-confirm": Scenario("The patient answers C to confirm the appointment.", replying("C")),
    "reply-reschedule": Scenario("The patient answers R to reschedule the appointment.", replying("R")),
    "reply-question": Scenario("The patient asks a free text question about the appointment.", replying(QUESTION)),
    "stop": Scenario("The patient sends STOP and Sent reports the opt out.", stop),
    "dental-reminder": Scenario(
        "A morning of reminders for five patients with delivered, rerouted, failed, confirmed, asked and STOP outcomes.",
        dental_reminder,
    ),
    "bad-signature": Scenario("An event whose signature does not match the body, which the receiver refuses with 401.", refusing("bad-signature", "queued with a bad signature", 401, "signature_mismatch")),
    "old-timestamp": Scenario("A correctly signed event with a timestamp an hour old, which the receiver refuses with 401.", refusing("old-timestamp", "queued with an old timestamp", 401, "timestamp_out_of_range")),
    "duplicate": Scenario("The same event delivered twice, which the receiver stores once and answers as a duplicate.", duplicate),
    "missing-headers": Scenario("An event without its signature header, which the receiver refuses with 400.", refusing("missing-headers", "queued without a signature header", 400, "missing_headers")),
    "wrong-secret": Scenario("An event signed with a different secret, which the receiver refuses with 401.", refusing("wrong-secret", "queued signed with another secret", 401, "signature_mismatch")),
}
