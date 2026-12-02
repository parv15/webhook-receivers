import type { Request } from 'express';

export interface Refusal {
  at: string;
  code: string;
  status: number;
  check: string;
  version: 1 | 2;
  headers: string[];
  bodyBytes: number | null;
  skewSeconds: number | null;
}

const CAPACITY = 50;
const MAX_SKEW_INPUT = 1000000000000;

const CHECKS: Record<string, string> = {
  secret_not_configured: 'secret',
  payload_too_large: 'size',
  missing_headers: 'headers',
  invalid_timestamp: 'timestamp',
  timestamp_out_of_range: 'timestamp',
  signature_mismatch: 'signature',
  invalid_payload: 'payload',
  processing_failed: 'processing',
};

const KEPT_HEADERS = new Set([
  'content-type',
  'content-encoding',
  'content-length',
  'transfer-encoding',
]);

const entries: Refusal[] = [];

export function recordRefusal(req: Request, status: number, code: string): void {
  const check = CHECKS[code];
  if (check === undefined) return;
  // The raw header list is used because the body parser step removes content-encoding from req.headers.
  const names = new Set(
    req.rawHeaders
      .filter((_, index) => index % 2 === 0)
      .map((name) => name.toLowerCase())
      .filter(
        (name) =>
          name.startsWith('webhook-') || name.startsWith('x-webhook-') || KEPT_HEADERS.has(name),
      ),
  );
  const version2 = 'webhook-id' in req.headers;
  const stamp = req.get(version2 ? 'webhook-timestamp' : 'x-webhook-timestamp');
  const sent = stamp !== undefined && /^-?[0-9]+$/.test(stamp) ? Number(stamp) : null;
  const unread = code === 'secret_not_configured' || code === 'payload_too_large';
  entries.push({
    at: new Date().toISOString(),
    code,
    status,
    check,
    version: version2 ? 2 : 1,
    headers: [...names].sort(),
    bodyBytes: unread ? null : req.body instanceof Buffer ? req.body.byteLength : 0,
    skewSeconds:
      sent !== null && Math.abs(sent) <= MAX_SKEW_INPUT
        ? Math.floor(Date.now() / 1000) - sent
        : null,
  });
  if (entries.length > CAPACITY) entries.shift();
}

export const recentRefusals = (): Refusal[] => [...entries].reverse();
