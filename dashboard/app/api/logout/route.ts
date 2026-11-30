import { clearedCookie, isSecure } from '@/lib/session';

export const dynamic = 'force-dynamic';

export function POST(request: Request) {
  return new Response(null, { status: 303, headers: { location: '/login', 'set-cookie': clearedCookie(isSecure(request)), 'cache-control': 'no-store' } });
}
