import type { NextRequest } from 'next/server';
import { receiverGet, receiverPost } from '@/lib/receiver';
import { isValidSession, SESSION_COOKIE } from '@/lib/session';
import { ATTENTION_ID_PATTERN, MESSAGE_ID_PATTERN } from '@/lib/types';

export const dynamic = 'force-dynamic';

const LISTS = new Set(['events', 'messages', 'replies', 'opt-outs', 'stats', 'attention', 'refused']);
const MAX_QUERY_LENGTH = 512;

const respond = (body: unknown, status = 200) => Response.json(body, { status, headers: { 'cache-control': 'no-store' } });
const error = (status: number, code: string, message: string) => respond({ error: message, code }, status);

function allowed(segments: string[]): boolean {
  if (segments.length === 1) return LISTS.has(segments[0]!);
  return segments.length === 2 && segments[0] === 'messages' && MESSAGE_ID_PATTERN.test(segments[1]!);
}

export async function GET(request: NextRequest, { params }: { params: Promise<{ path: string[] }> }) {
  if (!isValidSession(request.cookies.get(SESSION_COOKIE)?.value)) {
    return error(401, 'session_required', 'Sign in again to keep seeing live data.');
  }

  const { path } = await params;
  const search = request.nextUrl.search;
  if (!allowed(path)) return error(404, 'not_found', 'That path is not available.');
  if (search.length > MAX_QUERY_LENGTH) return error(400, 'invalid_query', 'The query string is too long.');

  const result = await receiverGet<unknown>(path.join('/'), search);
  if (!result.ok) return error(result.status, result.problem.code, result.problem.message);
  return respond(result.data);
}

function resolveId(segments: string[]): string | null {
  if (segments.length !== 3 || segments[0] !== 'attention' || segments[2] !== 'resolve') return null;
  let id: string;
  try {
    id = decodeURIComponent(segments[1]!);
  } catch {
    return null;
  }
  return ATTENTION_ID_PATTERN.test(id) ? id : null;
}

function sameOrigin(request: NextRequest): boolean {
  const origin = request.headers.get('origin');
  if (origin === null) return true;
  try {
    return new URL(origin).host === (request.headers.get('host') ?? request.nextUrl.host);
  } catch {
    return false;
  }
}

export async function POST(request: NextRequest, { params }: { params: Promise<{ path: string[] }> }) {
  if (!isValidSession(request.cookies.get(SESSION_COOKIE)?.value)) {
    return error(401, 'session_required', 'Sign in again to keep seeing live data.');
  }
  if (!sameOrigin(request)) return error(403, 'forbidden_origin', 'The request came from a different site.');

  const id = resolveId((await params).path);
  if (!id) return error(404, 'not_found', 'That path is not available.');

  const result = await receiverPost<unknown>(`attention/${encodeURIComponent(id)}/resolve`);
  if (!result.ok) return error(result.status, result.problem.code, result.problem.message);
  return respond(result.data);
}
