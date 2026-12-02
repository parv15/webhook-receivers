import 'server-only';
import { adminToken, receiverUrl } from './env';
import type { Initial, Problem, ReceiverStatus } from './types';

const TIMEOUT_MS = 8000;

export type Result<T> = { ok: true; data: T } | { ok: false; status: number; problem: Problem };

const fail = (status: number, code: string, message: string): Result<never> => ({ ok: false, status, problem: { code, message } });

const unreachable = () => fail(502, 'receiver_unreachable', 'The receiver did not answer. Check RECEIVER_URL and make sure the receiver is running.');
const unauthorized = () =>
  fail(502, 'receiver_unauthorized', 'Check RECEIVER_URL and ADMIN_TOKEN. The token in the dashboard must match the ADMIN_TOKEN set on the receiver.');
const adminDisabled = () =>
  fail(502, 'receiver_admin_disabled', 'The receiver has no ADMIN_TOKEN, so it does not serve its data. Set ADMIN_TOKEN on the receiver, use the same value in the dashboard and restart both.');
const invalidResponse = () => fail(502, 'receiver_invalid_response', 'The server at RECEIVER_URL did not answer like a webhook receiver. Check RECEIVER_URL.');

const isObject = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null && !Array.isArray(value);

async function receiverCall<T>(method: 'GET' | 'POST', path: string, search: string): Promise<Result<T>> {
  let response: Response;
  try {
    response = await fetch(`${receiverUrl()}/api/${path}${search}`, {
      method,
      headers: { authorization: `Bearer ${adminToken()}` },
      cache: 'no-store',
      redirect: 'manual',
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
  } catch {
    return unreachable();
  }

  const body: unknown = await response.json().catch(() => null);
  if (response.ok) return isObject(body) ? { ok: true, data: body as T } : invalidResponse();

  const code = isObject(body) && typeof body.code === 'string' ? body.code : '';
  const message = isObject(body) && typeof body.error === 'string' ? body.error : '';
  if (response.status === 401) return unauthorized();
  if (response.status === 403 && code === 'admin_disabled') return adminDisabled();
  if (response.status === 404 && code === 'not_found') return fail(404, 'not_found', 'The receiver has no record of that.');
  if (response.status === 400 && code === 'invalid_query') return fail(400, 'invalid_query', message || 'The receiver rejected the query.');
  if (response.status >= 500 || !code) return fail(502, 'receiver_error', `The receiver answered with an error (status ${response.status}). Check the receiver logs.`);
  return invalidResponse();
}

export const receiverGet = <T>(path: string, search = '') => receiverCall<T>('GET', path, search);

export const receiverPost = <T>(path: string) => receiverCall<T>('POST', path, '');

export async function receiverStatus(): Promise<ReceiverStatus> {
  const base = receiverUrl();
  let address = base;
  try {
    address = new URL(base).host;
  } catch {}

  try {
    const health = await fetch(`${base}/healthz`, { cache: 'no-store', redirect: 'manual', signal: AbortSignal.timeout(TIMEOUT_MS) });
    if (!health.ok) return { reachable: false, stack: null, address };
  } catch {
    return { reachable: false, stack: null, address };
  }

  const root: unknown = await fetch(`${base}/`, { cache: 'no-store', redirect: 'manual', signal: AbortSignal.timeout(TIMEOUT_MS) })
    .then((response) => response.json())
    .catch(() => null);
  return { reachable: true, stack: isObject(root) && typeof root.stack === 'string' ? root.stack : null, address };
}

export function initial<T>(result: Result<T>): Initial<T> {
  return result.ok ? { data: result.data, problem: null } : { data: null, problem: result.problem };
}
