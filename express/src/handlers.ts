import type { DatabaseSync } from 'node:sqlite';
import { normalizeTime } from './db.ts';
import { enqueue, type MessageKind, messageText, optOutText, replyText } from './outbox.ts';

export type JsonObject = Record<string, unknown>;

export interface Delivery {
  eventId: string;
  envelope: JsonObject;
  payload: JsonObject;
  eventTime: string;
  receivedAt: string;
}

const RANKS: Record<string, number> = {
  QUEUED: 1,
  SCHEDULED: 1,
  ROUTED: 2,
  SENT: 3,
  FAILED: 4,
  FILTERED: 4,
  BLOCKED: 4,
  CANCELLED: 4,
  DELIVERED: 5,
  READ: 6,
};
const COMPLIANCE_KEYWORDS = new Set([
  'stop',
  'cancel',
  'unsubscribe',
  'quit',
  'end',
  'start',
  'unstop',
  'subscribe',
  'help',
  'info',
]);

const PSEUDO_CHANNELS = new Set(['sent', 'auto']);

const rank = (status: string) => RANKS[status] ?? 1;
const text = (value: unknown) => (typeof value === 'string' ? value : null);

const MESSAGE_KINDS: Record<string, MessageKind> = {
  'message.failed': 'failed',
  'message.blocked': 'blocked',
  'message.filtered': 'filtered',
};

const isKeyword = (body: string | null) =>
  body !== null && COMPLIANCE_KEYWORDS.has(body.trim().toLowerCase());

/**
 * Add your own logic here. This runs inside the same SQLite transaction that
 * stores the event, so a thrown error rolls everything back and Sent retries.
 * The alert outbox row is written last, and only when alerts are switched on.
 */
export function handleDelivery(db: DatabaseSync, delivery: Delivery, alerts: boolean): void {
  const { envelope, payload, eventId, receivedAt } = delivery;
  const field = envelope.field;
  const event = text(envelope.event);
  let alert: { kind: string; messageId: string | null; text: string } | null = null;
  if (field === 'message' && event === 'message.received') {
    if (storeReply(db, delivery) && !isKeyword(text(payload.text))) {
      alert = { kind: 'reply', messageId: text(payload.message_id), text: replyText(payload) };
    }
  } else if (field === 'message') {
    const kind = event === null ? undefined : MESSAGE_KINDS[event];
    if (projectMessage(db, delivery) && kind) {
      alert = { kind, messageId: text(payload.message_id), text: messageText(kind, payload) };
    }
  } else if (field === 'contact' && (event === 'contact.opt_out' || event === 'contact.opt_in')) {
    if (storeOptOut(db, delivery)) {
      alert = { kind: 'opt_out', messageId: null, text: optOutText(payload) };
    }
  }
  // Add your own logic above this line. It runs inside the delivery transaction, before the alert row is written.
  if (alerts && alert) enqueue(db, eventId, alert, receivedAt);
}

function projectMessage(db: DatabaseSync, { payload, eventTime, receivedAt }: Delivery): boolean {
  const messageId = payload.message_id;
  const rawStatus = payload.message_status;
  if (typeof messageId !== 'string' || typeof rawStatus !== 'string') return false;
  const status = rawStatus.toUpperCase();
  const row = db.prepare('SELECT * FROM messages WHERE message_id = ?').get(messageId) as
    | {
        status: string;
        channel: string | null;
        template_name: string | null;
        scheduled_at: string | null;
        last_event_at: string;
      }
    | undefined;
  const channel = text(payload.channel);
  const keptChannel = channel === null || PSEUDO_CHANNELS.has(channel.toLowerCase());
  if (!row) {
    db.prepare(
      `INSERT INTO messages (message_id, status, channel, template_name, reason_code, reason,
         scheduled_at, last_event_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`,
    ).run(
      messageId,
      status,
      keptChannel ? null : channel,
      text(payload.template_name),
      text(payload.reason_code),
      text(payload.reason),
      text(payload.scheduled_at),
      eventTime,
      receivedAt,
    );
    return true;
  }
  const current = rank(row.status);
  const next = rank(status);
  const settled = row.status === 'DELIVERED' || row.status === 'READ';
  if (settled && !(status === 'READ' && next > current)) return false;
  if (eventTime < row.last_event_at) return false;
  if (eventTime === row.last_event_at && next < current) return false;
  db.prepare(
    `UPDATE messages SET status = ?, channel = ?, template_name = ?, reason_code = ?, reason = ?,
       scheduled_at = ?, last_event_at = ?, updated_at = ? WHERE message_id = ?`,
  ).run(
    status,
    keptChannel ? row.channel : channel,
    text(payload.template_name) ?? row.template_name,
    text(payload.reason_code),
    text(payload.reason),
    text(payload.scheduled_at) ?? row.scheduled_at,
    eventTime,
    receivedAt,
    messageId,
  );
  return true;
}

function storeReply(db: DatabaseSync, { payload, eventTime }: Delivery): boolean {
  const messageId = payload.message_id;
  const from = payload.inbound_number;
  if (typeof messageId !== 'string' || typeof from !== 'string') return false;
  const body = text(payload.text);
  const result = db
    .prepare(
      `INSERT OR IGNORE INTO replies (message_id, from_number, to_number, text, channel,
       compliance_keyword, received_at) VALUES (?, ?, ?, ?, ?, ?, ?)`,
    )
    .run(
      messageId,
      from,
      text(payload.outbound_number),
      body,
      text(payload.channel),
      isKeyword(body) ? 1 : 0,
      normalizeTime(payload.received_at, eventTime),
    );
  return result.changes === 1;
}

function storeOptOut(db: DatabaseSync, { payload, eventTime }: Delivery): boolean {
  const phone = payload.from;
  const optedOut = payload.opt_out;
  if (typeof phone !== 'string' || typeof optedOut !== 'boolean') return false;
  const result = db
    .prepare(
      `INSERT INTO opt_outs (phone, opted_out, source, event_at) VALUES (?, ?, ?, ?)
     ON CONFLICT(phone) DO UPDATE SET opted_out = excluded.opted_out,
       source = excluded.source, event_at = excluded.event_at
     WHERE excluded.event_at >= opt_outs.event_at`,
    )
    .run(phone, optedOut ? 1 : 0, text(payload.source), eventTime);
  return result.changes === 1;
}
