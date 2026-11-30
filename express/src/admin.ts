import type { DatabaseSync } from 'node:sqlite';
import type { NextFunction, Request, Response } from 'express';
import { Router } from 'express';
import type { Config } from './config.ts';
import { safeEqual } from './verify.ts';

export class HttpError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

type Row = Record<string, string | number | null>;

function requireAdmin(config: Config) {
  return (req: Request, _res: Response, next: NextFunction) => {
    if (config.adminToken === '') {
      throw new HttpError(403, 'admin_disabled', 'The admin API is disabled. Set ADMIN_TOKEN.');
    }
    const header = req.get('authorization') ?? '';
    const token = header.startsWith('Bearer ') ? header.slice('Bearer '.length) : '';
    if (!safeEqual(token, config.adminToken)) {
      throw new HttpError(401, 'unauthorized', 'A valid bearer token is required.');
    }
    next();
  };
}

function limitParam(req: Request): number {
  const raw = req.query.limit;
  if (raw === undefined) return 50;
  const limit = typeof raw === 'string' && /^\d+$/.test(raw) ? Number(raw) : 0;
  if (limit < 1 || limit > 200) {
    throw new HttpError(400, 'invalid_query', 'limit must be an integer from 1 to 200.');
  }
  return limit;
}

function eventShape(row: Row) {
  let payload: unknown = {};
  try {
    const parsed = JSON.parse(String(row.body)) as { payload?: unknown };
    if (parsed.payload && typeof parsed.payload === 'object' && !Array.isArray(parsed.payload)) {
      payload = parsed.payload;
    }
  } catch {}
  return {
    seq: row.seq,
    id: row.id,
    field: row.field,
    event: row.event,
    messageId: row.message_id,
    timestamp: row.event_timestamp,
    receivedAt: row.received_at,
    signatureVersion: row.signature_version,
    payload,
  };
}

const messageShape = (row: Row) => ({
  messageId: row.message_id,
  status: row.status,
  channel: row.channel,
  templateName: row.template_name,
  reasonCode: row.reason_code,
  reason: row.reason,
  scheduledAt: row.scheduled_at,
  lastEventAt: row.last_event_at,
  updatedAt: row.updated_at,
});

const replyShape = (row: Row) => ({
  messageId: row.message_id,
  from: row.from_number,
  to: row.to_number,
  text: row.text,
  channel: row.channel,
  complianceKeyword: row.compliance_keyword === 1,
  receivedAt: row.received_at,
});

const optOutShape = (row: Row) => ({
  phone: row.phone,
  optedOut: row.opted_out === 1,
  source: row.source,
  eventAt: row.event_at,
});

export function adminRouter(config: Config, db: DatabaseSync): Router {
  const router = Router();
  const all = (sql: string, ...args: (string | number)[]) => db.prepare(sql).all(...args) as Row[];
  const count = (sql: string) => (db.prepare(sql).get() as { n: number }).n;
  const methodNotAllowed = () => {
    throw new HttpError(405, 'method_not_allowed', 'This method is not allowed on this path.');
  };

  router.use(requireAdmin(config));

  router
    .route('/events')
    .get((req, res) => {
      const limit = limitParam(req);
      const where: string[] = [];
      const args: (string | number)[] = [];
      const { before, field, messageId } = req.query;
      if (before !== undefined) {
        if (typeof before !== 'string' || !/^\d+$/.test(before)) {
          throw new HttpError(400, 'invalid_query', 'before must be an integer.');
        }
        where.push('seq < ?');
        args.push(Number(before));
      }
      if (typeof field === 'string') {
        where.push('field = ?');
        args.push(field);
      }
      if (typeof messageId === 'string') {
        where.push('message_id = ?');
        args.push(messageId);
      }
      const clause = where.length > 0 ? `WHERE ${where.join(' AND ')}` : '';
      const rows = all(`SELECT * FROM events ${clause} ORDER BY seq DESC LIMIT ?`, ...args, limit);
      const last = rows[rows.length - 1];
      res.json({
        events: rows.map(eventShape),
        nextBefore: rows.length >= limit && last ? last.seq : null,
      });
    })
    .all(methodNotAllowed);

  router
    .route('/messages')
    .get((req, res) => {
      const rows = all('SELECT * FROM messages ORDER BY updated_at DESC LIMIT ?', limitParam(req));
      res.json({ messages: rows.map(messageShape) });
    })
    .all(methodNotAllowed);

  router
    .route('/messages/:id')
    .get((req, res) => {
      const id = String(req.params.id);
      const [message] = all('SELECT * FROM messages WHERE message_id = ?', id);
      if (!message) throw new HttpError(404, 'not_found', 'No message with that id.');
      const events = all('SELECT * FROM events WHERE message_id = ? ORDER BY seq ASC', id);
      res.json({ message: messageShape(message), events: events.map(eventShape) });
    })
    .all(methodNotAllowed);

  router
    .route('/replies')
    .get((req, res) => {
      const rows = all('SELECT * FROM replies ORDER BY received_at DESC LIMIT ?', limitParam(req));
      res.json({ replies: rows.map(replyShape) });
    })
    .all(methodNotAllowed);

  router
    .route('/opt-outs')
    .get((req, res) => {
      const rows = all('SELECT * FROM opt_outs ORDER BY event_at DESC LIMIT ?', limitParam(req));
      res.json({ optOuts: rows.map(optOutShape) });
    })
    .all(methodNotAllowed);

  router
    .route('/stats')
    .get((_req, res) => {
      const byField: Record<string, number> = {};
      for (const row of all('SELECT field, COUNT(*) AS n FROM events GROUP BY field')) {
        byField[String(row.field)] = Number(row.n);
      }
      res.json({
        events: count('SELECT COUNT(*) AS n FROM events'),
        messages: count('SELECT COUNT(*) AS n FROM messages'),
        replies: count('SELECT COUNT(*) AS n FROM replies'),
        optOuts: count('SELECT COUNT(*) AS n FROM opt_outs'),
        byField,
      });
    })
    .all(methodNotAllowed);

  return router;
}
