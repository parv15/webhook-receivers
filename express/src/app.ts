import type { DatabaseSync } from 'node:sqlite';
import express, {
  type ErrorRequestHandler,
  type NextFunction,
  type Request,
  type RequestHandler,
  type Response,
} from 'express';
import { adminRouter, HttpError } from './admin.ts';
import type { Config } from './config.ts';
import { inTransaction } from './db.ts';
import { handleDelivery, type JsonObject } from './handlers.ts';
import { signatureMatches, TOLERANCE_SECONDS } from './verify.ts';

const MAX_BODY_BYTES = 1048576;
const RFC3339 = /^\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-]\d{2}:\d{2})$/;

function methodNotAllowed(): never {
  throw new HttpError(405, 'method_not_allowed', 'This method is not allowed on this path.');
}

function normalizeTime(value: unknown, fallback: string): string {
  if (typeof value !== 'string' || !RFC3339.test(value)) return fallback;
  const ms = Date.parse(value);
  return Number.isNaN(ms) ? fallback : new Date(ms).toISOString();
}

function webhookRoute(config: Config, db: DatabaseSync): RequestHandler {
  return (req: Request, res: Response) => {
    const header = (name: string) => req.get(name) || undefined;
    const version2 = req.get('webhook-id') !== undefined;
    const signedId = header(version2 ? 'webhook-id' : 'x-webhook-id');
    const eventId = version2 ? signedId : header('x-webhook-event-id');
    const timestamp = header(version2 ? 'webhook-timestamp' : 'x-webhook-timestamp');
    const signature = header(version2 ? 'webhook-signature' : 'x-webhook-signature');
    if (!signedId || !eventId || !timestamp || !signature) {
      throw new HttpError(400, 'missing_headers', 'Required webhook headers are missing.');
    }
    if (!/^-?\d+$/.test(timestamp)) {
      throw new HttpError(400, 'invalid_timestamp', 'The webhook timestamp is not an integer.');
    }
    if (Math.abs(Date.now() / 1000 - Number(timestamp)) > TOLERANCE_SECONDS) {
      throw new HttpError(
        401,
        'timestamp_out_of_range',
        'The webhook timestamp is too old or new.',
      );
    }
    const raw: Buffer = Buffer.isBuffer(req.body) ? req.body : Buffer.alloc(0);
    if (!signatureMatches(config.webhookSecret, signedId, timestamp, raw, signature)) {
      throw new HttpError(401, 'signature_mismatch', 'The webhook signature does not match.');
    }
    const rawText = raw.toString('utf8');
    let envelope: JsonObject;
    try {
      const parsed: unknown = JSON.parse(rawText);
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error();
      envelope = parsed as JsonObject;
      if (typeof envelope.field !== 'string') throw new Error();
      const inner = envelope.payload;
      if (inner !== undefined && (!inner || typeof inner !== 'object' || Array.isArray(inner))) {
        throw new Error();
      }
    } catch {
      throw new HttpError(400, 'invalid_payload', 'The body must be a JSON object with a field.');
    }
    const payload = (envelope.payload ?? {}) as JsonObject;
    const receivedAt = new Date().toISOString();
    const eventTime = normalizeTime(envelope.timestamp, receivedAt);
    try {
      const duplicate = inTransaction(db, () => {
        const inserted = db
          .prepare(
            `INSERT OR IGNORE INTO events (id, field, event, message_id, event_timestamp,
               received_at, signature_version, body) VALUES (?, ?, ?, ?, ?, ?, ?, ?)`,
          )
          .run(
            eventId,
            envelope.field as string,
            typeof envelope.event === 'string' ? envelope.event : null,
            typeof payload.message_id === 'string' ? payload.message_id : null,
            eventTime,
            receivedAt,
            version2 ? 2 : 1,
            rawText,
          );
        if (inserted.changes === 0) return true;
        handleDelivery(db, { envelope, payload, eventTime, receivedAt });
        return false;
      });
      res.json({ result: duplicate ? 'duplicate' : 'processed', eventId });
    } catch (error) {
      console.error('Processing failed:', error);
      throw new HttpError(500, 'processing_failed', 'The event could not be processed.');
    }
  };
}

const errorHandler: ErrorRequestHandler = (err, _req, res, _next) => {
  if (res.headersSent) return;
  if (err instanceof HttpError) {
    res.status(err.status).json({ error: err.message, code: err.code });
    return;
  }
  if (err?.type === 'entity.too.large') {
    res.status(413).json({ error: 'The body is larger than 1 MiB.', code: 'payload_too_large' });
    return;
  }
  console.error(err);
  res.status(500).json({ error: 'An unexpected error occurred.', code: 'internal_error' });
};

export function createApp(config: Config, db: DatabaseSync) {
  const app = express();
  app.disable('x-powered-by');
  app.use((req: Request, res: Response, next: NextFunction) => {
    res.set('X-Content-Type-Options', 'nosniff');
    if (req.path.startsWith('/api/')) res.set('Cache-Control', 'no-store');
    next();
  });

  app
    .route('/healthz')
    .get((_req, res) => res.json({ ok: true }))
    .all(methodNotAllowed);
  app
    .route('/')
    .get((_req, res) => res.json({ service: 'webhook-receiver', stack: 'express' }))
    .all(methodNotAllowed);

  const requireSecret: RequestHandler = (_req, _res, next) => {
    if (config.webhookSecret === '') {
      throw new HttpError(503, 'secret_not_configured', 'SENT_DM_WEBHOOK_SECRET is not set.');
    }
    next();
  };
  app
    .route('/webhooks/sent')
    .post(
      requireSecret,
      express.raw({ type: () => true, limit: MAX_BODY_BYTES }),
      webhookRoute(config, db),
    )
    .all(methodNotAllowed);

  app.use('/api', adminRouter(config, db));

  app.use(() => {
    throw new HttpError(404, 'not_found', 'No such path.');
  });
  app.use(errorHandler);
  return app;
}
