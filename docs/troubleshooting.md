# Troubleshooting refused and missing deliveries

This page is for a developer whose webhook deliveries are refused, or whose events do not show up in the dashboard. Start by finding out which check refused the delivery. Then look up the code in the table and read the section for the cause that fits.

Every example uses the receiver on `http://localhost:8000`. Use `3000` for Express and `8080` for Gin.

## See why a delivery was refused

A refused delivery is never stored in the events table, so the events list stays empty. The receiver keeps a short record of each refusal in memory instead.

### The admin API

`GET /api/refused` returns the last 50 refused deliveries, newest first. It needs the admin bearer token.

```bash
curl -H "Authorization: Bearer $ADMIN_TOKEN" http://localhost:8000/api/refused
```

A sample response for two refusals:

```json
{
  "refused": [
    {
      "at": "2026-03-02T15:04:11.482Z",
      "code": "timestamp_out_of_range",
      "status": 401,
      "check": "timestamp",
      "version": 2,
      "headers": ["content-length", "content-type", "webhook-id", "webhook-signature", "webhook-timestamp"],
      "bodyBytes": 412,
      "skewSeconds": 3601
    },
    {
      "at": "2026-03-02T15:02:50.119Z",
      "code": "missing_headers",
      "status": 400,
      "check": "headers",
      "version": 2,
      "headers": ["content-length", "content-type", "webhook-id", "webhook-timestamp"],
      "bodyBytes": 412,
      "skewSeconds": 3598
    }
  ]
}
```

The fields mean the following:

- `code` and `status` are the machine code and the HTTP status that the receiver answered with.
- `check` names the step that refused the delivery: `secret`, `size`, `headers`, `timestamp`, `signature`, `payload` or `processing`.
- `version` is 2 when a `webhook-id` header arrived and 1 otherwise.
- `headers` lists only the names of the `webhook-` and `x-webhook-` headers that arrived, plus `content-type`, `content-encoding`, `content-length` and `transfer-encoding` when present. Compare it with the headers your sender should send. In the second entry above, `webhook-signature` is missing, which is what a proxy that removes headers looks like.
- `bodyBytes` is the number of body bytes the receiver read, or `null` when it did not read the body. Compare it with the size Sent sent. A smaller number means something in front of the receiver cut or changed the body.
- `skewSeconds` is the receiver's clock minus the timestamp header, in whole seconds. A positive number means the timestamp is in the past. It is `null` when the header is missing or is not an integer.

The list never contains the body, a signature, the secret or a header value. It lives in memory, so a restart empties it, and a receiver that is behind a load balancer with several instances keeps one list per instance.

### The dashboard

The `Refused deliveries` page of the dashboard shows the same list with the check, the header names, the body size and the clock skew, and it explains each code. Open `/refused` on the dashboard. The page needs `RECEIVER_URL` and `ADMIN_TOKEN` to be set, as every dashboard page does.

### Reproduce each refusal on purpose

`scripts/simulate.py` posts signed events for a fictional dental clinic. These scenarios are built to be refused, and the script exits with 0 when the receiver answers the way the scenario expects. Replace `whsec_YOUR_SECRET` with the value of `SENT_DM_WEBHOOK_SECRET`.

| To reproduce | Run |
| --- | --- |
| `missing_headers` | `python scripts/simulate.py --url http://localhost:8000/webhooks/sent --secret whsec_YOUR_SECRET --scenario missing-headers` |
| `timestamp_out_of_range` | `python scripts/simulate.py --url http://localhost:8000/webhooks/sent --secret whsec_YOUR_SECRET --scenario old-timestamp` |
| `signature_mismatch` with a changed body | `python scripts/simulate.py --url http://localhost:8000/webhooks/sent --secret whsec_YOUR_SECRET --scenario bad-signature` |
| `signature_mismatch` with a wrong secret | `python scripts/simulate.py --url http://localhost:8000/webhooks/sent --secret whsec_YOUR_SECRET --scenario wrong-secret` |

The other refusal codes come from the setup and not from the scenario. Start the receiver with an empty `SENT_DM_WEBHOOK_SECRET` and run any scenario to get `secret_not_configured`. Post a body over 1 MiB to get `payload_too_large`. Run `python scripts/simulate.py --list` to see every scenario.

After a run, call `GET /api/refused` and check that the entry has the code you expect.

## Every refusal code

Sent treats every answer outside 2xx as a failed delivery and retries it. A version 2 webhook is retried after 5 seconds, 5 minutes, 30 minutes and 2 hours, and Sent turns the webhook off after ten events in a row fail. A refusal that a retry cannot fix, such as `signature_mismatch`, therefore repeats until you fix the cause, and the retries only add noise.

| Code | Status | Check | Likely causes | Fix |
| --- | --- | --- | --- | --- |
| `secret_not_configured` | 503 | `SENT_DM_WEBHOOK_SECRET` is empty. The receiver checks it before it reads the body. | The `register` command was not run, the receiver was not restarted after it, or the variable is not set in the environment of a deployed service. | Run `register`, copy the secret into the environment of the running receiver and restart it. |
| `payload_too_large` | 413 | The body is larger than 1 MiB. | A very large payload, or a proxy such as nginx that has its own body limit. | Check `bodyBytes` and the limit of every proxy in front of the receiver. See [the body limit](#the-1-mib-body-limit). |
| `missing_headers` | 400 | The id, the timestamp or the signature header is missing or empty. Version 2 needs `webhook-id`, `webhook-timestamp` and `webhook-signature`. Version 1 needs `X-Webhook-Id`, `X-Webhook-Event-Id`, `X-Webhook-Timestamp` and `X-Webhook-Signature`. | A proxy or gateway that removes or renames headers, or a request that did not come from Sent. | Compare `headers` in `/api/refused` with the list for the version. See [proxies](#a-proxy-or-gateway-changes-the-request). |
| `invalid_timestamp` | 400 | The timestamp header is not an integer of Unix seconds. | A gateway that rewrites the header, or a hand written test request. | Send the value that Sent sent, for example `1772463851`. |
| `timestamp_out_of_range` | 401 | The timestamp is more than 300 seconds from the receiver's clock, in either direction. | The receiver's clock is wrong, or a request was replayed later, or Sent retried a delivery after a long outage and your proxy held it. | Read `skewSeconds`. See [clock skew](#clock-skew). |
| `signature_mismatch` | 401 | No signature in the header matches the HMAC of `id.timestamp.body` computed with your secret. | The body was changed before the check, the body is base64 encoded, the secret is wrong, rotated or pasted with extra characters, or the receiver uses the wrong version headers. | Work through the sections below, starting with [the body is parsed first](#the-framework-parsed-the-body-before-verifying). |
| `invalid_payload` | 400 | The signature matched, but the body is not a JSON object with a string `field`. | A hand written request with a valid signature but a body that is not an event. Sent itself does not send this. | Post the event shape that the [README](../README.md#what-each-event-does) lists. The signature is already correct. |
| `processing_failed` | 500 | Your handler or the database threw inside the delivery transaction. The event was rolled back and not stored. | An exception in code that you added, a locked or full database, or a failed alert outbox insert. | Read the receiver's log for the error. Sent retries the delivery, and the retry works once the cause is fixed. |

The check order is: secret, size, headers, timestamp, signature, payload, processing. A refusal tells you that every earlier check passed.

## The framework parsed the body before verifying

The signature covers the exact bytes that Sent sent. A framework that parses the JSON and serializes it again changes spaces, key order or number formats, so the signature no longer matches. This is a common cause of `signature_mismatch` in code that you write yourself. The receivers in this repository read the raw bytes first, and the entry in `/api/refused` gives no hint about this cause, so check your own handler when the secret and the clock are right. Read the raw bytes first, verify, then parse.

Express: do not mount `express.json()` in front of the webhook route. Use `express.raw` on that route, as `express/src/app.ts` does, or keep the bytes with a `verify` callback.

```ts
app.post('/webhooks/sent', express.raw({ type: '*/*', limit: '1mb' }), (req, res) => {
  const rawBody: Buffer = req.body;
  // verify with rawBody, then JSON.parse(rawBody.toString('utf8'))
});

app.use(express.json({
  verify: (req, _res, buf) => {
    (req as { rawBody?: Buffer }).rawBody = buf;
  },
}));
```

The second form is for an app that already uses `express.json` everywhere. It keeps the original bytes on the request, and you verify with `req.rawBody`.

FastAPI: read `await request.body()` before anything else touches the request. Do not declare a Pydantic model as a parameter of the webhook route, because FastAPI parses the body to build it.

```python
@app.post("/webhooks/sent")
async def webhook(request: Request) -> Response:
    body = await request.body()
    # verify with body, then json.loads(body)
```

Gin: call `c.GetRawData()` and not `c.ShouldBindJSON`, which decodes the body into a struct.

```go
body, err := c.GetRawData()
// verify with body, then json.Unmarshal(body, &event)
```

Next.js route handlers: call `await request.text()` and not `await request.json()`. Verify the string, then `JSON.parse` it.

```ts
export async function POST(request: Request) {
  const body = await request.text();
  // verify with body, then JSON.parse(body)
}
```

Whatever the framework, a middleware that reads the body earlier, such as a logger or a body parser mounted for the whole app, causes the same problem.

## The body arrives base64 encoded

Serverless platforms often hand your code the body as a base64 string. On AWS Lambda behind API Gateway the event has `isBase64Encoded: true` and `body` holds the base64 text. If you verify that string, the signature never matches. Decode first, then verify the decoded bytes.

TypeScript:

```ts
import type { APIGatewayProxyEventV2 } from 'aws-lambda';

export async function handler(event: APIGatewayProxyEventV2) {
  const raw = event.isBase64Encoded
    ? Buffer.from(event.body ?? '', 'base64')
    : Buffer.from(event.body ?? '', 'utf8');
  // verify with raw, using the header values from event.headers
}
```

Python:

```python
import base64

def handler(event, context):
    body = event.get("body") or ""
    raw = base64.b64decode(body) if event.get("isBase64Encoded") else body.encode("utf-8")
    # verify with raw, using the header values from event["headers"]
```

API Gateway can also give header names in a different case than the sender used, so read them without regard to case. The receivers in this repository do not run on Lambda, so this code belongs in your own handler.

## A proxy or gateway changes the request

A reverse proxy, load balancer, CDN or firewall sits between Sent and the receiver in most real deployments. It can refuse the request itself, or pass on a different request than the one Sent sent. Use `bodyBytes` and `headers` in `/api/refused` to see what actually arrived. If a refusal does not appear in `/api/refused` at all, the request never reached the receiver, and the proxy log is the place to look.

nginx:

- The default `client_max_body_size` is 1m, and nginx answers 413 itself when a body is larger. That answer comes from nginx and does not appear in `/api/refused`. Raise the limit on the webhook location if your events are large, and keep it at or below the 1 MiB limit of the receiver.
- Request buffering can delay a slow upload, but it keeps the bytes unchanged. Make sure no Lua or njs script rewrites the request body.
- Header names with underscores are dropped by default (`underscores_in_headers off`). Sent's names use hyphens, so this matters only for a proxy that renames them.
- A layer that compresses or decompresses the request body changes its bytes. The `content-encoding` entry in `headers` shows whether the request arrived with an encoding.
- Pass the original `Host` and any `webhook-` headers through. Check with `proxy_set_header` that nothing overwrites them.

Cloudflare or another CDN or web application firewall:

- A bot rule, a managed challenge or a WAF rule can answer 403 or a challenge page before the request reaches the receiver. Look in the firewall events of your provider for blocked requests to `/webhooks/sent`, and allow the path or Sent's requests.
- A transform that rewrites the body, minifies JSON or changes headers breaks the signature. Turn off body and header transforms for the webhook path.
- Check the product's own documentation for the exact setting names, because they differ and change.

In every case, send a test delivery with `python -m receiver.cli test` (or the matching command of your stack) and then look at `/api/refused`. If the entry is there, the request reached the receiver and its fields tell you what changed. If it is not there, the proxy answered.

## The secret is wrong or was rotated

The signing secret belongs to one webhook. These are the usual mistakes:

- The receiver still has the secret of an old webhook. Run `register` again, which writes the new secret into `.env`, and restart the receiver. A running receiver reads the secret only at startup.
- A secret was rotated in Sent. For 24 hours after a rotation Sent signs each delivery with the old and the new secret, and the signature header holds two tokens. The receiver accepts the delivery when either token matches, so there is no outage as long as you update the secret within that time.
- The secret in a deployed service (Render, Docker, a secrets manager) was never updated. Copy `SENT_DM_WEBHOOK_SECRET` from your `.env` into that environment.
- The secret belongs to another webhook, for example one registered for a different tunnel address. Use the secret of the webhook that points at this receiver.

To check the setup without Sent, run `python scripts/simulate.py` with your secret and the `delivered` scenario. A `processed` answer means the secret is right, and a 401 means it is not.

## The secret was pasted with extra characters

The secret looks like `whsec_` followed by base64 text. The receivers decode that text into the key, so any extra character changes the key.

- A leading or trailing space or a newline is part of the value when it is set in the process environment. The `.env` loader trims whitespace and removes surrounding quotes, but a variable set by Docker, a service dashboard or a shell is used as it is. Remove the whitespace and the quotes there.
- A secret that is not valid base64 never matches. The receivers answer `signature_mismatch` and do not tell you that the secret is malformed.
- The `whsec_` prefix is optional in the three receivers, because they remove it when it is present. The base64 text after it must be complete. A secret copied from a screen that cut off its end is the usual problem.
- The key is the decoded bytes. Do not use the `whsec_...` text itself as the HMAC key in your own code. Remove the prefix and base64 decode the rest first.

## Clock skew

The receiver refuses a timestamp that is more than 300 seconds from its own clock, in either direction. Read `skewSeconds` in `/api/refused`:

- A value above 300 means the timestamp is in the past. Either the receiver's clock is ahead, or the request reached the receiver late, or it is a replay.
- A value below -300 means the timestamp is in the future, so the receiver's clock is behind.
- A value of several thousand seconds usually means a machine whose clock stopped, such as a paused virtual machine or a laptop that slept, or a request that a proxy held for a long time.

Fix the clock with NTP. On Linux, `timedatectl status` shows whether the system clock is synchronized. On a virtual machine or a container host, make sure time synchronization is on at the host. Do not raise the 300 second window to hide a wrong clock, because that window is what limits replay of a captured request.

## Duplicate and retried deliveries

Sent retries any delivery that does not get a 2xx answer, and it can also deliver the same event more than once. The receivers store the event id in the same transaction as its effects, so a second delivery answers 200 with `{"result": "duplicate"}` and changes nothing. A duplicate is not a refusal, so it does not appear in `/api/refused`.

Answer 2xx quickly. Do the slow work, such as calling another service or posting to chat, after the answer, or in the alert outbox worker, and never inside the request. A slow answer makes Sent time out and retry, and the retry arrives while the first request is still running.

Use the event id, which is the `webhook-id` header in version 2 and `X-Webhook-Event-Id` in version 1, as the key that makes your own side effects safe to repeat. `python scripts/simulate.py --scenario duplicate` shows the behavior.

## The 1 MiB body limit

The receivers refuse a body larger than 1 MiB with 413 `payload_too_large`, before they read it in full, and `bodyBytes` is `null` for that entry. If you see this code, check what is sending to the address. A scanner or a misconfigured client can post large bodies to a public URL. Also check proxy limits, which can answer 413 before the receiver sees the request (see [nginx](#a-proxy-or-gateway-changes-the-request)).

## The header names for version 1 and version 2

The receiver decides the version from one header. When a `webhook-id` header is present, even an empty one, it is version 2. Otherwise it is version 1.

| | Version 2 | Version 1 |
| --- | --- | --- |
| Id used in the signature | `webhook-id` | `X-Webhook-Id` |
| Event id used for deduplication | `webhook-id` | `X-Webhook-Event-Id` |
| Timestamp | `webhook-timestamp` | `X-Webhook-Timestamp` |
| Signature | `webhook-signature` | `X-Webhook-Signature` |

In both versions the signature header holds one or more tokens that look like `v1,BASE64`, separated by spaces. A custom client that mixes the two sets of names gets `missing_headers`. Use `--legacy` with `scripts/simulate.py` to post a version 1 delivery.

## Checklist

1. Call `GET /api/refused` and read the newest entry before you change anything.
2. Check that `SENT_DM_WEBHOOK_SECRET` is set in the environment of the running receiver and that you restarted it after `register`.
3. Check that the secret has no spaces, quotes or line breaks and is the secret of the webhook that points at this receiver.
4. Check that your code reads the raw body before any parser touches it, and that a base64 encoded body is decoded first.
5. Compare `headers` and `bodyBytes` with what Sent sent, and look for a proxy, gateway or firewall that changes the request or answers before it.
6. Compare `skewSeconds` with 300 and fix the clock with NTP.
7. Run `python scripts/simulate.py --scenario delivered` against the receiver to confirm that a correctly signed event is processed.
8. Answer 2xx quickly and move slow work into the outbox worker.
