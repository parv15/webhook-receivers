import 'server-only';
import { createHmac, scryptSync, timingSafeEqual } from 'node:crypto';
import { cookies } from 'next/headers';
import { dashboardPassword } from './env';

export const SESSION_COOKIE = 'receiver_dashboard_session';
const SESSION_SECONDS = 12 * 60 * 60;
const MAX_FAILURES = 5;
const FAILURE_WINDOW_MS = 5 * 60_000;

const failures = new Map<string, { count: number; resetAt: number }>();

let cachedKey: { password: string; key: Buffer } | undefined;

// The session signature uses a key derived from the password with scrypt, so the password itself never keys the HMAC.
const sessionKey = (password: string): Buffer => {
  if (cachedKey?.password !== password) cachedKey = { password, key: scryptSync(password, 'dashboard-session-key', 32) };
  return cachedKey.key;
};

const sign = (password: string, expires: string) => createHmac('sha256', sessionKey(password)).update(`dashboard-session:${expires}`).digest('base64url');

const digest = (value: string) => createHmac('sha256', 'compare').update(value).digest();
const same = (a: string, b: string) => timingSafeEqual(digest(a), digest(b));

export function isValidSession(value: string | undefined): boolean {
  const password = dashboardPassword();
  if (!password || !value) return false;
  const [expires, signature] = value.split('.');
  return Boolean(expires && signature) && Number(expires) > Date.now() && same(signature!, sign(password, expires!));
}

export type SessionState = 'setup' | 'signed-in' | 'signed-out';

export async function sessionState(): Promise<SessionState> {
  if (!dashboardPassword()) return 'setup';
  return isValidSession((await cookies()).get(SESSION_COOKIE)?.value) ? 'signed-in' : 'signed-out';
}

export function isSecure(request: Request): boolean {
  return new URL(request.url).protocol === 'https:' || request.headers.get('x-forwarded-proto')?.split(',')[0]?.trim() === 'https';
}

const cookieFlags = (maxAge: number, secure: boolean) => `Path=/; HttpOnly; SameSite=Lax; Max-Age=${maxAge}${secure ? '; Secure' : ''}`;

export const clearedCookie = (secure: boolean) => `${SESSION_COOKIE}=; ${cookieFlags(0, secure)}`;

function clientAddress(headers: Headers): string {
  const forwarded = headers.get('x-forwarded-for')?.split(',').at(-1)?.trim();
  return forwarded || headers.get('x-real-ip') || 'unknown';
}

export type SignIn = { ok: true; cookie: string } | { ok: false; status: 401 | 429; error: string };

export function signIn(request: Request, supplied: string): SignIn {
  const password = dashboardPassword();
  const now = Date.now();
  for (const [address, entry] of failures) {
    if (entry.resetAt <= now) failures.delete(address);
  }

  const key = clientAddress(request.headers);
  const record = failures.get(key);
  if (record && record.count >= MAX_FAILURES) {
    return { ok: false, status: 429, error: 'Too many attempts. Try again in a few minutes.' };
  }
  if (!password || !same(supplied, password)) {
    failures.set(key, { count: (record?.count ?? 0) + 1, resetAt: record?.resetAt ?? now + FAILURE_WINDOW_MS });
    return { ok: false, status: 401, error: 'That password is not right.' };
  }

  failures.delete(key);
  const expires = String(now + SESSION_SECONDS * 1000);
  return { ok: true, cookie: `${SESSION_COOKIE}=${expires}.${sign(password, expires)}; ${cookieFlags(SESSION_SECONDS, isSecure(request))}` };
}
