import assert from 'node:assert/strict';
import { after, afterEach, before, beforeEach, describe, test } from 'node:test';
import { NextRequest } from 'next/server';
import { POST as login } from '@/app/api/login/route';
import { POST as logout } from '@/app/api/logout/route';
import { GET as receiverRoute } from '@/app/api/receiver/[...path]/route';
import { GET as healthz } from '@/app/healthz/route';
import { SESSION_COOKIE, signIn } from '@/lib/session';
import { closedPortUrl, type FakeReceiver, requestFrom, sendJson, startFakeReceiver, uniqueAddress } from './helpers';

const PASSWORD = 'maple-street-dental';
let fake: FakeReceiver;
const saved = { url: process.env.RECEIVER_URL, token: process.env.ADMIN_TOKEN, password: process.env.DASHBOARD_PASSWORD };

before(async () => {
  fake = await startFakeReceiver();
});

after(async () => {
  await fake.close();
});

beforeEach(() => {
  process.env.RECEIVER_URL = fake.url;
  process.env.ADMIN_TOKEN = 'admin-token-2';
  process.env.DASHBOARD_PASSWORD = PASSWORD;
  fake.seen.length = 0;
  fake.handler = (_request, response) => sendJson(response, 200, { ok: true });
});

afterEach(() => {
  for (const [key, value] of [
    ['RECEIVER_URL', saved.url],
    ['ADMIN_TOKEN', saved.token],
    ['DASHBOARD_PASSWORD', saved.password],
  ] as const) {
    if (value === undefined) delete process.env[key];
    else process.env[key] = value;
  }
});

const postLogin = (body: string, address = uniqueAddress(), headers: Record<string, string> = {}) =>
  login(requestFrom(address, 'http://dashboard.test/api/login', { method: 'POST', body, headers }));
const passwordBody = (password: unknown) => JSON.stringify({ password });

function sessionCookie(): string {
  const result = signIn(requestFrom(uniqueAddress()), PASSWORD);
  assert.ok(result.ok);
  return result.cookie.split(';')[0]!;
}

function receiverGetRequest(path: string[], query = '', cookie: string | null = sessionCookie()) {
  const url = `http://dashboard.test/api/receiver/${path.join('/')}${query}`;
  const request = new NextRequest(url, { headers: cookie ? { cookie } : {} });
  return receiverRoute(request, { params: Promise.resolve({ path }) });
}

describe('POST /api/login', () => {
  test('answers 413 when content-length is over 4096 bytes', async () => {
    const response = await postLogin(passwordBody(PASSWORD), uniqueAddress(), { 'content-length': '4097' });
    assert.equal(response.status, 413);
    assert.deepEqual(await response.json(), { error: 'The request is too large.' });
  });

  test('accepts a content-length of exactly 4096 bytes', async () => {
    const response = await postLogin(passwordBody(PASSWORD), uniqueAddress(), { 'content-length': '4096' });
    assert.equal(response.status, 200);
  });

  test('answers 400 for invalid JSON', async () => {
    const response = await postLogin('{not json');
    assert.equal(response.status, 400);
    assert.deepEqual(await response.json(), { error: 'The request body is not valid JSON.' });
  });

  test('answers 400 for a body cut off at 4096 characters', async () => {
    const response = await postLogin(JSON.stringify({ password: PASSWORD, padding: 'x'.repeat(5000) }));
    assert.equal(response.status, 400);
  });

  test('answers 401 when the password is not a string', async () => {
    const response = await postLogin(passwordBody(12345));
    assert.equal(response.status, 401);
    assert.equal(response.headers.get('set-cookie'), null);
  });

  test('answers 401 when the body has no password', async () => {
    assert.equal((await postLogin('{}')).status, 401);
  });

  test('answers 401 when the body is not an object', async () => {
    assert.equal((await postLogin('null')).status, 401);
    assert.equal((await postLogin('"text"')).status, 401);
  });

  test('counts a non string password as a failure', async () => {
    const address = uniqueAddress();
    for (let i = 0; i < 5; i++) assert.equal((await postLogin(passwordBody(null), address)).status, 401);
    assert.equal((await postLogin(passwordBody(PASSWORD), address)).status, 429);
  });

  test('answers 401 for a wrong password', async () => {
    const response = await postLogin(passwordBody('wrong'));
    assert.equal(response.status, 401);
    assert.deepEqual(await response.json(), { error: 'That password is not right.' });
  });

  test('answers 429 after five wrong passwords', async () => {
    const address = uniqueAddress();
    for (let i = 0; i < 5; i++) assert.equal((await postLogin(passwordBody('wrong'), address)).status, 401);
    const response = await postLogin(passwordBody('wrong'), address);
    assert.equal(response.status, 429);
    assert.match((await response.json()).error, /Too many attempts/);
  });

  test('sets the session cookie on success', async () => {
    const response = await postLogin(passwordBody(PASSWORD));
    assert.equal(response.status, 200);
    assert.deepEqual(await response.json(), { ok: true });
    const cookie = response.headers.get('set-cookie') ?? '';
    assert.ok(cookie.startsWith(`${SESSION_COOKIE}=`));
    assert.match(cookie, /HttpOnly/);
    assert.match(cookie, /SameSite=Lax/);
  });

  test('marks every login response as not cacheable', async () => {
    for (const response of [await postLogin('{'), await postLogin(passwordBody('wrong')), await postLogin(passwordBody(PASSWORD))]) {
      assert.equal(response.headers.get('cache-control'), 'no-store');
    }
  });
});

describe('POST /api/logout', () => {
  test('redirects to /login with 303', () => {
    const response = logout(new Request('http://dashboard.test/api/logout', { method: 'POST' }));
    assert.equal(response.status, 303);
    assert.equal(response.headers.get('location'), '/login');
    assert.equal(response.headers.get('cache-control'), 'no-store');
  });

  test('clears the session cookie', () => {
    const response = logout(new Request('http://dashboard.test/api/logout', { method: 'POST' }));
    assert.equal(response.headers.get('set-cookie'), `${SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0`);
  });

  test('marks the cleared cookie Secure behind https', () => {
    const response = logout(new Request('http://dashboard.test/api/logout', { method: 'POST', headers: { 'x-forwarded-proto': 'https' } }));
    assert.match(response.headers.get('set-cookie') ?? '', /; Secure$/);
  });

  test('marks the cleared cookie Secure for an https url', () => {
    const response = logout(new Request('https://dashboard.test/api/logout', { method: 'POST' }));
    assert.match(response.headers.get('set-cookie') ?? '', /; Secure$/);
  });
});

describe('GET /api/receiver', () => {
  test('answers 401 session_required without a cookie', async () => {
    const response = await receiverGetRequest(['stats'], '', null);
    assert.equal(response.status, 401);
    assert.equal((await response.json()).code, 'session_required');
    assert.equal(fake.seen.length, 0);
  });

  test('answers 401 session_required for a forged cookie', async () => {
    const response = await receiverGetRequest(['stats'], '', `${SESSION_COOKIE}=${Date.now() + 60_000}.forged`);
    assert.equal(response.status, 401);
    assert.equal(fake.seen.length, 0);
  });

  test('answers 401 session_required when no dashboard password is configured', async () => {
    const cookie = sessionCookie();
    delete process.env.DASHBOARD_PASSWORD;
    const response = await receiverGetRequest(['stats'], '', cookie);
    assert.equal(response.status, 401);
  });

  for (const name of ['events', 'messages', 'replies', 'opt-outs', 'stats']) {
    test(`allows the ${name} list`, async () => {
      const response = await receiverGetRequest([name]);
      assert.equal(response.status, 200);
      assert.equal(fake.seen[0]?.url, `/api/${name}`);
    });
  }

  test('allows a message by id', async () => {
    const response = await receiverGetRequest(['messages', 'msg-123-ABC']);
    assert.equal(response.status, 200);
    assert.equal(fake.seen[0]?.url, '/api/messages/msg-123-ABC');
  });

  test('allows a message id of 64 characters', async () => {
    assert.equal((await receiverGetRequest(['messages', 'a'.repeat(64)])).status, 200);
  });

  test('rejects a message id of 65 characters', async () => {
    const response = await receiverGetRequest(['messages', 'a'.repeat(65)]);
    assert.equal(response.status, 404);
    assert.equal(fake.seen.length, 0);
  });

  const blocked: [string, string[]][] = [
    ['an unknown name', ['secrets']],
    ['an empty path', []],
    ['messages with an extra segment', ['messages', 'msg-1', 'events']],
    ['events with an id', ['events', 'evt-1']],
    ['a path traversal in the id', ['messages', '..%2Fx']],
    ['a decoded path traversal in the id', ['messages', '../stats']],
    ['a dot segment', ['messages', '..']],
    ['an id with a space', ['messages', 'msg 1']],
    ['an id with an underscore', ['messages', 'msg_1']],
    ['an empty id', ['messages', '']],
    ['a different parent with an id', ['replies', 'msg-1']],
    ['a name in a different case', ['Stats']],
  ];
  for (const [name, path] of blocked) {
    test(`answers 404 not_found for ${name}`, async () => {
      const response = await receiverGetRequest(path);
      assert.equal(response.status, 404);
      assert.equal((await response.json()).code, 'not_found');
      assert.equal(fake.seen.length, 0);
    });
  }

  test('answers 400 invalid_query when the query is over 512 characters', async () => {
    const response = await receiverGetRequest(['events'], `?x=${'a'.repeat(510)}`);
    assert.equal(response.status, 400);
    assert.equal((await response.json()).code, 'invalid_query');
    assert.equal(fake.seen.length, 0);
  });

  test('accepts a query of exactly 512 characters', async () => {
    const response = await receiverGetRequest(['events'], `?x=${'a'.repeat(509)}`);
    assert.equal(response.status, 200);
  });

  test('forwards the query string and the admin token to the receiver', async () => {
    await receiverGetRequest(['events'], '?limit=20&before=7');
    assert.equal(fake.seen[0]?.url, '/api/events?limit=20&before=7');
    assert.equal(fake.seen[0]?.authorization, 'Bearer admin-token-2');
  });

  test('returns the receiver body with cache-control no-store', async () => {
    fake.handler = (_request, response) => sendJson(response, 200, { messages: [{ messageId: 'msg-1', status: 'DELIVERED' }] });
    const response = await receiverGetRequest(['messages']);
    assert.equal(response.status, 200);
    assert.equal(response.headers.get('cache-control'), 'no-store');
    assert.deepEqual(await response.json(), { messages: [{ messageId: 'msg-1', status: 'DELIVERED' }] });
  });

  test('passes a receiver 404 through as an error and code', async () => {
    fake.handler = (_request, response) => sendJson(response, 404, { error: 'missing', code: 'not_found' });
    const response = await receiverGetRequest(['messages', 'msg-9']);
    assert.equal(response.status, 404);
    assert.deepEqual(await response.json(), { error: 'The receiver has no record of that.', code: 'not_found' });
    assert.equal(response.headers.get('cache-control'), 'no-store');
  });

  test('passes a receiver 400 invalid_query through with its message', async () => {
    fake.handler = (_request, response) => sendJson(response, 400, { error: 'limit is too large', code: 'invalid_query' });
    const response = await receiverGetRequest(['events'], '?limit=9999');
    assert.equal(response.status, 400);
    assert.deepEqual(await response.json(), { error: 'limit is too large', code: 'invalid_query' });
  });

  test('maps a receiver 401 to a 502 receiver_unauthorized', async () => {
    fake.handler = (_request, response) => sendJson(response, 401, { error: 'no', code: 'unauthorized' });
    const response = await receiverGetRequest(['stats']);
    assert.equal(response.status, 502);
    assert.equal((await response.json()).code, 'receiver_unauthorized');
  });

  test('maps a receiver 500 to a 502 receiver_error', async () => {
    fake.handler = (_request, response) => sendJson(response, 500, {});
    const response = await receiverGetRequest(['stats']);
    assert.equal(response.status, 502);
    assert.equal((await response.json()).code, 'receiver_error');
  });

  test('maps an unreachable receiver to a 502 receiver_unreachable', async () => {
    process.env.RECEIVER_URL = await closedPortUrl();
    const response = await receiverGetRequest(['stats']);
    assert.equal(response.status, 502);
    assert.equal((await response.json()).code, 'receiver_unreachable');
  });

  test('never includes the admin token in an error response', async () => {
    fake.handler = (_request, response) => sendJson(response, 401, {});
    const response = await receiverGetRequest(['stats']);
    assert.doesNotMatch(await response.text(), /admin-token-2/);
  });
});

describe('GET /healthz', () => {
  test('answers 200 with ok true', async () => {
    const response = healthz();
    assert.equal(response.status, 200);
    assert.deepEqual(await response.json(), { ok: true });
  });
});
