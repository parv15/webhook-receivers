# Use cases: reminders for Maple Street Dental

This page shows how the receivers fit a small dental clinic. Maple Street Dental texts appointment reminders through Sent. A patient gets a confirmation and a reminder, replies C to confirm or R to reschedule, and sometimes sends STOP. When a reminder fails, the front desk has to call the patient.

The receivers are the part that listens to Sent. They do not send texts. Your own code sends messages through the Sent API, and the receiver tells you what happened to them afterwards.

Each recipe names the Sent event, what the receiver does with it without any change, and where to add your own code. The places to add code are:

| Stack | File and function |
| --- | --- |
| Express | `handleDelivery` in `express/src/handlers.ts` |
| FastAPI | `apply_event` in `fastapi/receiver/handlers.py` |
| Gin | `Process` in `gin/internal/handlers/process.go` |

Your code in these functions runs inside the delivery transaction, the same one that stores the event. A statement that fails there rolls the event back and the receiver answers 500, so Sent delivers the event again. That is what you want for a quick database write and not for a slow call. Slow work, such as posting to a chat tool or calling a scheduling system over the network, belongs in a background worker after the transaction. The alert outbox is that worker for alerts, and you can follow its pattern in `express/src/outbox.ts`, `fastapi/receiver/outbox.py` and `gin/internal/outbox/outbox.go`.

Add your code above the line that writes the alert row, which is the last step of each function.

## Try every recipe without Sent

You can run all of these recipes against a local receiver with simulated events, with no tunnel and no real text. Start a receiver with a signing secret, then run a scenario. Replace `whsec_YOUR_SECRET` with the value of `SENT_DM_WEBHOOK_SECRET`.

```bash
python scripts/simulate.py --url http://localhost:8000/webhooks/sent --secret whsec_YOUR_SECRET --scenario dental-reminder
```

The `dental-reminder` scenario plays a morning of reminders for five patients. One is delivered, one is rerouted from WhatsApp to SMS, one fails, one replies C, one asks a question and one sends STOP. The [simulating section](#test-without-a-tunnel-and-without-real-texts) below lists the other scenarios.

## Sync delivery status to the schedule

The front desk's schedule should show whether a patient's reminder arrived.

- The Sent events are `message.queued`, `message.routed`, `message.sent`, `message.delivered`, `message.read`, `message.failed`, `message.blocked` and `message.filtered`.
- Out of the box, the receiver stores each event in `events` and keeps one row per message in `messages` with the latest `status`, `channel`, `reason_code` and `reason`. The status follows event time, so a late event does not move a message backwards, and a delivered message never becomes failed again.
- Read it with `GET /api/messages` for the list or `GET /api/messages/{id}` for one message and its events.
- Add your code to the handler when your schedule is in the same SQLite database or when a quick write is enough. For a schedule in another system, write a row to your own table inside the transaction and let a worker call the other system.

A FastAPI example, which keeps an `appointments` table of your own up to date. The table is yours and is not part of the receiver:

```python
    # Add your own logic here. It runs inside the delivery transaction, before the alert row is written.
    if field == "message" and isinstance(payload.get("message_id"), str):
        con.execute(
            "UPDATE appointments SET reminder_status = ? WHERE reminder_message_id = ?",
            (str(payload.get("message_status", "")).upper(), payload["message_id"]),
        )
```

In Express the same statement is `db.prepare('UPDATE appointments SET reminder_status = ? WHERE reminder_message_id = ?').run(...)` in `handleDelivery`. In Gin it is `tx.ExecContext(ctx, "UPDATE appointments ...", ...)` in `Process`. Keep the statement short and let it fail loudly, because a failure means Sent retries the event.

This statement also runs for an event that the message projection ignored as late. If your table should follow the receiver's rules, read the status back from `messages` after the projection and copy that instead.

## Alert the front desk when a reminder fails, is blocked or is filtered

The front desk must follow up when a reminder does not reach the patient.

- The Sent events are `message.failed`, `message.blocked` and `message.filtered`.
- Out of the box, the receiver writes one row to the `outbox` table when the event changed the stored message, and the message appears in `Needs attention` (`GET /api/attention`). A late or older event creates nothing, and neither does a duplicate delivery.
- Set `ALERT_WEBHOOK_URL` to a Slack incoming webhook to get the alert as a chat message. Leave it empty and no alerts are queued, but the attention list still works.

```bash
ALERT_WEBHOOK_URL=https://hooks.slack.com/services/YOUR/WEBHOOK/PATH
```

The address must start with `https://`, or with `http://` when the host is `localhost`, `127.0.0.1` or `[::1]`. Any other value stops the receiver at startup. The address is never logged and the API never returns it.

The receiver posts `{"text": "..."}` to that address. Phone numbers are masked, with the first two characters and the last four kept. The text of a failed reminder reads:

```text
Message failed (8ba7b830-9dad-11d1-80b4-00c04fd430c8) to +1******0100 on sms. DELIVERY_003: No sender number is active.
```

A blocked message reads the same way with `blocked`, and a filtered one with `filtered`. The channel is left out when it is `sent` or `auto`.

The alert settings are these:

| Variable | Default | Meaning |
| --- | --- | --- |
| `ALERT_RETRY_ATTEMPTS` | `5` | The number of tries per alert, from 1 to 20. |
| `ALERT_BACKOFF_MS` | `5000` | The wait after the first failed try. It doubles after each further failure and stops growing at one hour. |
| `ALERT_TIMEOUT_MS` | `10000` | The time limit for one request to the alert address. |

A failing Slack never makes Sent retry the delivery. The alert row is written in the delivery transaction, but a background worker sends it after the receiver has already answered 200. If Slack is down or slow, the worker retries with the backoff above, and after the last attempt it marks the row as failed and stops. The webhook route never waits for the worker. `GET /api/attention` shows the outbox counts (`pending`, `sent`, `failed`) and the last error, so you can see that alerts are failing. The receiver logs one line per failed attempt, `Alert for event <event_id> failed: <reason>.`, without the address or the text. Pending rows survive a restart. A row that was in flight when the process stopped is sent again, so an alert can arrive twice.

Add your own code to the handler when you want something other than a chat message, such as an email or a ticket. Write a row to your own table in the transaction, and send it from a worker.

## Route a free text reply to a person

A patient answers a reminder with a question such as `Can I move my cleaning to Friday?`. Someone at the front desk has to read it.

- The Sent event is `message.received`.
- Out of the box, the receiver stores the reply in `replies` with its `compliance_keyword` flag. A reply that is not a compliance keyword appears in `Needs attention` and creates an alert when `ALERT_WEBHOOK_URL` is set:

```text
Reply from +1******0148: Can I move my cleaning to Friday?
```

- The reply text is included as the patient typed it, up to 200 characters. Only the phone number is masked.
- When the front desk has dealt with it, resolve the item. The dashboard has a `Mark handled` button, and the API call is:

```bash
curl -X POST -H "Authorization: Bearer $ADMIN_TOKEN" \
  "http://localhost:8000/api/attention/reply:REPLY_MESSAGE_ID/resolve"
```

Use the `id` of the item from `GET /api/attention`, such as `reply:6ba7b810-9dad-11d1-80b4-00c04fd430c8`. A resolved reply stays resolved. A failed message that you resolved comes back when a newer failure event arrives for the same message.

## Treat C and R replies

The clinic asks patients to reply C to confirm and R to reschedule.

- The Sent event is `message.received`.
- C and R are not compliance keywords. The keywords are stop, cancel, unsubscribe, quit, end, start, unstop, subscribe, help and info. A reply of C or R is therefore stored as an ordinary reply, appears in `Needs attention` and creates an alert.
- The receiver stores and alerts. It does not read C as a confirmation, and it does not change any appointment. Your code decides what C and R mean.

A FastAPI example that records the answer for your own `appointments` table. It uses the text that the patient sent and the number it came from:

```python
    if field == "message" and event == "message.received":
        answer = str(payload.get("text", "")).strip().upper()
        if answer in ("C", "R"):
            con.execute(
                "UPDATE appointments SET answer = ? WHERE phone = ?",
                (answer, payload.get("inbound_number")),
            )
```

Matching the patient by phone number is a simplification. If one phone number can have two appointments, store the id of the reminder message when you send it and match on that.

A reply of C stays in the attention list until someone resolves it. If you handle it in code, resolve it from your code with the resolve call above, or accept that the front desk clears it.

Note that `compliance_keyword` is about the keywords that Sent handles itself. Words such as `yes` or `no` are not compliance keywords either.

## Honor STOP and sync consent to another system

A patient who sends STOP must not receive more texts.

- The Sent events are `message.received` for the reply and `contact.opt_out` for the consent change. Sent handles the keyword itself. It stops sending and reports the change as `contact.opt_out`. A contact who texts START opts back in, which Sent reports as `contact.opt_in` with `payload.opt_out` set to `false`.
- Out of the box, the receiver stores the STOP reply in `replies` with `compliance_keyword` set, which keeps it out of `Needs attention`. It records the latest choice of each contact in `opt_outs`, and an older event never overwrites a newer one. When the opt out row changed, the receiver creates an alert:

```text
Contact +1******0100 opted out (source INBOUND_KEYWORD).
```

A contact that opts back in reads `opted back in` instead. The part in brackets is left out when the event has no source.

- Read the current choices with `GET /api/opt-outs`. Each entry holds the phone number, `optedOut`, `source` and `eventAt`.
- To keep another system in step, for example the clinic's own patient list, add a statement to the handler for `contact.opt_out` and `contact.opt_in` that updates your table, as in the recipe for the schedule. Use `payload.from` as the phone number and `payload.opt_out` as the choice.

The receiver does not stop your own sending. Check the contact's opt out state before your code sends a text, and rely on Sent for the final enforcement. A message to an opted out patient comes back as `message.filtered`.

## Test without a tunnel and without real texts

`scripts/simulate.py` posts signed events to a receiver. `scripts/replay.py` posts a stored event again. `scripts/seed_demo.py` fills a receiver with a day of sample data. They need only Python 3 and no extra packages.

List the scenarios, then play one:

```bash
python scripts/simulate.py --list
python scripts/simulate.py --url http://localhost:8000/webhooks/sent --secret whsec_YOUR_SECRET --scenario reroute
python scripts/simulate.py --url http://localhost:8000/webhooks/sent --secret whsec_YOUR_SECRET --scenario reply-question --phone +14155550101 --delay 0.5
```

The delivery scenarios are `delivered`, `reroute`, `failed`, `blocked`, `filtered`, `reply-confirm`, `reply-reschedule`, `reply-question`, `stop` and `dental-reminder`. The refusal scenarios are `bad-signature`, `old-timestamp`, `duplicate`, `missing-headers` and `wrong-secret`. Add `--legacy` to sign with the version 1 headers.

Replay one stored event, for example to see what a duplicate does, or with `--new-id` to process it again as a new delivery. Use an event id from the events table of the same database file that the receiver uses:

```bash
python scripts/replay.py --db fastapi/data/events.db --event-id EVENT_ID --url http://localhost:8000/webhooks/sent --secret whsec_YOUR_SECRET
python scripts/replay.py --db fastapi/data/events.db --event-id EVENT_ID --url http://localhost:8000/webhooks/sent --secret whsec_YOUR_SECRET --new-id
```

Fill the dashboard with sample data:

```bash
python scripts/seed_demo.py --url http://localhost:8000/webhooks/sent --secret whsec_YOUR_SECRET
```

To test the alert path without Slack, run a small local server that accepts a POST and prints it, set `ALERT_WEBHOOK_URL=http://localhost:9000/` and play the `failed` scenario. An `http://` address is accepted when the host is `localhost`.

## A reroute

Sent can send a reminder on WhatsApp first and reroute it to SMS when WhatsApp fails. The `reroute` scenario plays this.

- The receiver gets `message.failed` for the WhatsApp attempt, then `message.queued` again for the SMS attempt, and finally `message.delivered`.
- The failed event creates one alert, because it changed the stored message. The alert names the channel, for example `on whatsapp`, and carries the reason code.
- The queued event that follows replaces the failure on the message row, so the message leaves the attention list while it is on its way. The attention list shows only the current state of a message and not its history.
- When the SMS attempt fails as well, the message is `FAILED` again, appears in the list again, and creates a second alert for the second failure.

The alert that was already sent about the WhatsApp failure stays in chat. The reroute does not retract it.
