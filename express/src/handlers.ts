import type { DatabaseSync } from 'node:sqlite';
import { normalizeTime } from './db.ts';

export type JsonObject = Record<string, unknown>;

export interface Delivery {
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

/**
 * Add your own logic here. This runs inside the same SQLite transaction that
 * stores the event, so a thrown error rolls everything back and Sent retries.
 */
export function handleDelivery(db: DatabaseSync, delivery: Delivery): void {
  const { envelope } = delivery;
  const field = envelope.field;
  const event = text(envelope.event);
  if (field === 'message' && event === 'message.received') {
    storeReply(db, delivery);
  } else if (field === 'message') {
    projectMessage(db, delivery);
  } else if (field === 'contact' && event === 'contact.opt_out') {
    storeOptOut(db, delivery);
  }
}

function projectMessage(db: DatabaseSync, { payload, eventTime, receivedAt }: Delivery): void {
  const messageId = payload.message_id;
  const rawStatus = payload.message_status;
  if (typeof messageId !== 'string' || typeof rawStatus !== 'string') return;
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
    return;
  }
  const current = rank(row.status);
  const next = rank(status);
  const settled = row.status === 'DELIVERED' || row.status === 'READ';
  if (settled && !(status === 'READ' && next > current)) return;
  if (eventTime < row.last_event_at) return;
  if (eventTime === row.last_event_at && next < current) return;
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
}

function storeReply(db: DatabaseSync, { payload, eventTime }: Delivery): void {
  const messageId = payload.message_id;
  const from = payload.inbound_number;
  if (typeof messageId !== 'string' || typeof from !== 'string') return;
  const body = text(payload.text);
  const keyword = body !== null && COMPLIANCE_KEYWORDS.has(body.trim().toLowerCase());
  db.prepare(
    `INSERT OR IGNORE INTO replies (message_id, from_number, to_number, text, channel,
       compliance_keyword, received_at) VALUES (?, ?, ?, ?, ?, ?, ?)`,
  ).run(
    messageId,
    from,
    text(payload.outbound_number),
    body,
    text(payload.channel),
    keyword ? 1 : 0,
    normalizeTime(payload.received_at, eventTime),
  );
}

function storeOptOut(db: DatabaseSync, { payload, eventTime }: Delivery): void {
  const phone = payload.from;
  const optedOut = payload.opt_out;
  if (typeof phone !== 'string' || typeof optedOut !== 'boolean') return;
  db.prepare(
    `INSERT INTO opt_outs (phone, opted_out, source, event_at) VALUES (?, ?, ?, ?)
     ON CONFLICT(phone) DO UPDATE SET opted_out = excluded.opted_out,
       source = excluded.source, event_at = excluded.event_at
     WHERE excluded.event_at >= opt_outs.event_at`,
  ).run(phone, optedOut ? 1 : 0, text(payload.source), eventTime);
}
