import type { DatabaseSync } from 'node:sqlite';
import type { Config } from './config.ts';

export type MessageKind = 'failed' | 'blocked' | 'filtered';

type Payload = Record<string, unknown>;

const POLL_MS = 250;
const BATCH = 10;
const LEASE_EXTRA_MS = 1000;
const MAX_BACKOFF_MS = 3600000;
const MAX_REPLY_CHARS = 200;

const str = (value: unknown) => (typeof value === 'string' ? value : null);

function mask(phone: string): string {
  const chars = Array.from(phone);
  if (chars.length <= 6) return '*'.repeat(chars.length);
  return chars.slice(0, 2).join('') + '*'.repeat(chars.length - 6) + chars.slice(-4).join('');
}

export function messageText(kind: MessageKind, payload: Payload): string {
  const id = str(payload.message_id);
  const to = str(payload.outbound_number);
  const channel = str(payload.channel);
  const code = str(payload.reason_code);
  const reason = str(payload.reason);
  let line = `Message ${kind}`;
  if (id !== null) line += ` (${id})`;
  if (to !== null) line += ` to ${mask(to)}`;
  if (channel !== null && !['sent', 'auto'].includes(channel.toLowerCase())) {
    line += ` on ${channel}`;
  }
  line += '.';
  const detail = code && reason ? `${code}: ${reason}` : code || reason;
  return detail ? `${line} ${detail}` : line;
}

export function replyText(payload: Payload): string {
  const from = str(payload.inbound_number) ?? '';
  const body = str(payload.text);
  let shown = '(no text)';
  if (body !== null) {
    const chars = Array.from(body);
    shown =
      chars.length > MAX_REPLY_CHARS ? `${chars.slice(0, MAX_REPLY_CHARS).join('')}...` : body;
  }
  return `Reply from ${mask(from)}: ${shown}`;
}

export function optOutText(payload: Payload): string {
  const source = str(payload.source);
  const state = payload.opt_out === true ? 'opted out' : 'opted back in';
  return `Contact ${mask(str(payload.from) ?? '')} ${state}${source === null ? '' : ` (source ${source})`}.`;
}

export function enqueue(
  db: DatabaseSync,
  eventId: string,
  alert: { kind: string; messageId: string | null; text: string },
  receivedAt: string,
): void {
  db.prepare(
    `INSERT INTO outbox (event_id, kind, message_id, text, created_at, attempts, next_attempt_at)
     VALUES (?, ?, ?, ?, ?, 0, ?) ON CONFLICT(event_id) DO NOTHING`,
  ).run(eventId, alert.kind, alert.messageId, alert.text, receivedAt, receivedAt);
}

interface DueRow {
  id: number;
  event_id: string;
  text: string;
  attempts: number;
}

export interface OutboxWorker {
  stop(): Promise<void>;
}

export function startOutbox(db: DatabaseSync, config: Config): OutboxWorker {
  const stopped = new AbortController();
  const iso = (ms = Date.now()) => new Date(ms).toISOString();

  async function send(text: string): Promise<string | null> {
    try {
      const response = await fetch(config.alertWebhookUrl, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text }),
        redirect: 'manual',
        signal: AbortSignal.any([stopped.signal, AbortSignal.timeout(config.alertTimeoutMs)]),
      });
      void response.body?.cancel().catch(() => {});
      return response.status >= 200 && response.status <= 299 ? null : `HTTP ${response.status}`;
    } catch (error) {
      return error instanceof Error && error.name === 'TimeoutError' ? 'timeout' : 'network error';
    }
  }

  async function deliver(row: DueRow): Promise<void> {
    const claimedAt = Date.now();
    const claim = db
      .prepare(
        `UPDATE outbox SET attempts = attempts + 1, next_attempt_at = ?
         WHERE id = ? AND sent_at IS NULL AND failed_at IS NULL AND next_attempt_at <= ?`,
      )
      .run(iso(claimedAt + config.alertTimeoutMs + LEASE_EXTRA_MS), row.id, iso(claimedAt));
    if (claim.changes !== 1) return;
    const attempts = row.attempts + 1;
    const error = await send(row.text);
    // A shutdown leaves the row claimed so it is retried after its lease.
    if (stopped.signal.aborted) return;
    if (error === null) {
      db.prepare('UPDATE outbox SET sent_at = ?, last_error = NULL WHERE id = ?').run(
        iso(),
        row.id,
      );
      return;
    }
    console.error(`Alert for event ${row.event_id} failed: ${error}.`);
    if (attempts >= config.alertRetryAttempts) {
      db.prepare('UPDATE outbox SET failed_at = ?, last_error = ? WHERE id = ?').run(
        iso(),
        error,
        row.id,
      );
      return;
    }
    const delay = Math.min(config.alertBackoffMs * 2 ** (attempts - 1), MAX_BACKOFF_MS);
    db.prepare('UPDATE outbox SET next_attempt_at = ?, last_error = ? WHERE id = ?').run(
      iso(Date.now() + delay),
      error,
      row.id,
    );
  }

  async function poll(): Promise<void> {
    try {
      const rows = db
        .prepare(
          `SELECT id, event_id, text, attempts FROM outbox
           WHERE sent_at IS NULL AND failed_at IS NULL AND next_attempt_at <= ?
           ORDER BY id LIMIT ?`,
        )
        .all(iso(), BATCH) as unknown as DueRow[];
      for (const row of rows) {
        if (stopped.signal.aborted) return;
        await deliver(row);
      }
    } catch (error) {
      if (!stopped.signal.aborted) console.error('Alert worker error:', error);
    }
  }

  let current: Promise<void> | null = null;
  const timer = setInterval(() => {
    if (current) return;
    current = poll().finally(() => {
      current = null;
    });
  }, POLL_MS);
  timer.unref();

  return {
    async stop() {
      clearInterval(timer);
      stopped.abort();
      await current;
    },
  };
}
