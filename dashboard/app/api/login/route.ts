import { signIn } from '@/lib/session';

export const dynamic = 'force-dynamic';

const MAX_BODY_BYTES = 4096;

const respond = (body: unknown, status: number, headers: Record<string, string> = {}) =>
  Response.json(body, { status, headers: { 'cache-control': 'no-store', ...headers } });

export async function POST(request: Request) {
  if (Number(request.headers.get('content-length') ?? 0) > MAX_BODY_BYTES) {
    return respond({ error: 'The request is too large.' }, 413);
  }
  let password = '';
  try {
    const body: unknown = JSON.parse((await request.text()).slice(0, MAX_BODY_BYTES));
    if (typeof body === 'object' && body !== null && 'password' in body && typeof body.password === 'string') password = body.password;
  } catch {
    return respond({ error: 'The request body is not valid JSON.' }, 400);
  }

  const result = signIn(request, password);
  if (!result.ok) return respond({ error: result.error }, result.status);
  return respond({ ok: true }, 200, { 'set-cookie': result.cookie });
}
