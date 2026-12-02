import assert from 'node:assert/strict';
import { after, afterEach, before, beforeEach, describe, test } from 'node:test';
import { initial, receiverGet, receiverPost, receiverStatus } from '@/lib/receiver';
import { closedPortUrl, type FakeReceiver, sendJson, startFakeReceiver } from './helpers';

let fake: FakeReceiver;
const saved = { url: process.env.RECEIVER_URL, token: process.env.ADMIN_TOKEN };

before(async () => {
  fake = await startFakeReceiver();
});

after(async () => {
  await fake.close();
});

beforeEach(() => {
  process.env.RECEIVER_URL = fake.url;
  process.env.ADMIN_TOKEN = 'admin-token-1';
  fake.seen.length = 0;
});

afterEach(() => {
  if (saved.url === undefined) delete process.env.RECEIVER_URL;
  else process.env.RECEIVER_URL = saved.url;
  if (saved.token === undefined) delete process.env.ADMIN_TOKEN;
  else process.env.ADMIN_TOKEN = saved.token;
});

const answer = (status: number, body: unknown) => {
  fake.handler = (_request, response) => sendJson(response, status, body);
};

describe('receiverGet', () => {
  test('sends the admin token as a bearer header', async () => {
    answer(200, {});
    await receiverGet('stats');
    assert.equal(fake.seen[0]?.authorization, 'Bearer admin-token-1');
  });

  test('requests the path under /api with the query string', async () => {
    answer(200, {});
    await receiverGet('messages', '?limit=5&status=FAILED');
    assert.equal(fake.seen[0]?.method, 'GET');
    assert.equal(fake.seen[0]?.url, '/api/messages?limit=5&status=FAILED');
  });

  test('requests a nested path without a query string', async () => {
    answer(200, {});
    await receiverGet('messages/msg-123');
    assert.equal(fake.seen[0]?.url, '/api/messages/msg-123');
  });

  test('returns the body of a 200 object response', async () => {
    answer(200, { messages: [{ messageId: 'msg-1' }] });
    assert.deepEqual(await receiverGet('messages'), { ok: true, data: { messages: [{ messageId: 'msg-1' }] } });
  });

  for (const [name, body] of [
    ['an array', []],
    ['a string', 'hello'],
    ['null', null],
    ['a number', 7],
  ] as const) {
    test(`maps a 200 response with ${name} to receiver_invalid_response`, async () => {
      answer(200, body);
      const result = await receiverGet('stats');
      assert.equal(result.ok, false);
      assert.deepEqual(result.ok ? null : [result.status, result.problem.code], [502, 'receiver_invalid_response']);
    });
  }

  test('maps a 200 response that is not JSON to receiver_invalid_response', async () => {
    fake.handler = (_request, response) => {
      response.writeHead(200, { 'content-type': 'text/html' });
      response.end('<html></html>');
    };
    const result = await receiverGet('stats');
    assert.equal(result.ok ? '' : result.problem.code, 'receiver_invalid_response');
  });

  test('maps 401 to receiver_unauthorized with status 502', async () => {
    answer(401, { error: 'unauthorized', code: 'unauthorized' });
    const result = await receiverGet('stats');
    assert.deepEqual(result.ok ? null : [result.status, result.problem.code], [502, 'receiver_unauthorized']);
  });

  test('maps 403 admin_disabled to receiver_admin_disabled with status 502', async () => {
    answer(403, { error: 'disabled', code: 'admin_disabled' });
    const result = await receiverGet('stats');
    assert.deepEqual(result.ok ? null : [result.status, result.problem.code], [502, 'receiver_admin_disabled']);
  });

  test('maps 403 with another code to receiver_invalid_response', async () => {
    answer(403, { error: 'nope', code: 'forbidden' });
    const result = await receiverGet('stats');
    assert.equal(result.ok ? '' : result.problem.code, 'receiver_invalid_response');
  });

  test('maps 404 not_found to a 404 not_found problem', async () => {
    answer(404, { error: 'missing', code: 'not_found' });
    const result = await receiverGet('messages/msg-404');
    assert.deepEqual(result.ok ? null : [result.status, result.problem.code], [404, 'not_found']);
  });

  test('maps a 404 without the not_found code to receiver_error', async () => {
    answer(404, { message: 'Cannot GET' });
    const result = await receiverGet('messages/msg-404');
    assert.deepEqual(result.ok ? null : [result.status, result.problem.code], [502, 'receiver_error']);
  });

  test('passes the receiver message through for 400 invalid_query', async () => {
    answer(400, { error: 'limit must be a number', code: 'invalid_query' });
    const result = await receiverGet('events', '?limit=x');
    assert.deepEqual(result.ok ? null : [result.status, result.problem], [400, { code: 'invalid_query', message: 'limit must be a number' }]);
  });

  test('uses a default message for 400 invalid_query without one', async () => {
    answer(400, { code: 'invalid_query' });
    const result = await receiverGet('events', '?limit=x');
    assert.deepEqual(result.ok ? null : [result.status, result.problem], [400, { code: 'invalid_query', message: 'The receiver rejected the query.' }]);
  });

  test('maps 500 to receiver_error and names the status', async () => {
    answer(500, { error: 'boom', code: 'internal' });
    const result = await receiverGet('stats');
    assert.equal(result.ok ? 0 : result.status, 502);
    assert.equal(result.ok ? '' : result.problem.code, 'receiver_error');
    assert.match(result.ok ? '' : result.problem.message, /status 500/);
  });

  test('maps an error response without a code to receiver_error', async () => {
    answer(418, { error: 'teapot' });
    const result = await receiverGet('stats');
    assert.equal(result.ok ? '' : result.problem.code, 'receiver_error');
  });

  test('maps an error response with an unrecognized code to receiver_invalid_response', async () => {
    answer(409, { error: 'conflict', code: 'conflict' });
    const result = await receiverGet('stats');
    assert.equal(result.ok ? '' : result.problem.code, 'receiver_invalid_response');
  });

  test('maps a connection refused to receiver_unreachable', async () => {
    process.env.RECEIVER_URL = await closedPortUrl();
    const result = await receiverGet('stats');
    assert.deepEqual(result.ok ? null : [result.status, result.problem.code], [502, 'receiver_unreachable']);
  });

  test('does not follow a redirect and does not send the token elsewhere', async () => {
    fake.handler = (request, response) => {
      if (request.url === '/api/stats') {
        response.writeHead(302, { location: '/elsewhere' });
        response.end();
      } else sendJson(response, 200, {});
    };
    const result = await receiverGet('stats');
    assert.deepEqual(fake.seen.map((seen) => seen.url), ['/api/stats']);
    assert.equal(result.ok ? '' : result.problem.code, 'receiver_error');
  });
});

describe('receiverPost', () => {
  test('sends a POST with the bearer token and no query string', async () => {
    answer(200, { id: 'message:msg-1', resolvedAt: '2026-01-15T17:30:05.000Z' });
    const result = await receiverPost('attention/message%3Amsg-1/resolve');
    assert.deepEqual([fake.seen[0]?.method, fake.seen[0]?.url, fake.seen[0]?.authorization], ['POST', '/api/attention/message%3Amsg-1/resolve', 'Bearer admin-token-1']);
    assert.deepEqual(result, { ok: true, data: { id: 'message:msg-1', resolvedAt: '2026-01-15T17:30:05.000Z' } });
  });

  test('maps 404 not_found to a 404 not_found problem', async () => {
    answer(404, { error: 'missing', code: 'not_found' });
    const result = await receiverPost('attention/reply%3Ax/resolve');
    assert.deepEqual(result.ok ? null : [result.status, result.problem.code], [404, 'not_found']);
  });

  test('maps 401 to receiver_unauthorized and 403 admin_disabled to receiver_admin_disabled', async () => {
    answer(401, { code: 'unauthorized' });
    const first = await receiverPost('attention/reply%3Ax/resolve');
    assert.equal(first.ok ? '' : first.problem.code, 'receiver_unauthorized');
    answer(403, { code: 'admin_disabled' });
    const second = await receiverPost('attention/reply%3Ax/resolve');
    assert.equal(second.ok ? '' : second.problem.code, 'receiver_admin_disabled');
  });

  test('maps 500, a non object body and a refused connection like receiverGet', async () => {
    answer(500, {});
    const server = await receiverPost('attention/reply%3Ax/resolve');
    assert.deepEqual(server.ok ? null : [server.status, server.problem.code], [502, 'receiver_error']);
    answer(200, []);
    const invalid = await receiverPost('attention/reply%3Ax/resolve');
    assert.equal(invalid.ok ? '' : invalid.problem.code, 'receiver_invalid_response');
    process.env.RECEIVER_URL = await closedPortUrl();
    const down = await receiverPost('attention/reply%3Ax/resolve');
    assert.deepEqual(down.ok ? null : [down.status, down.problem.code], [502, 'receiver_unreachable']);
  });

  test('does not follow a redirect', async () => {
    fake.handler = (_request, response) => {
      response.writeHead(302, { location: '/elsewhere' });
      response.end();
    };
    const result = await receiverPost('attention/reply%3Ax/resolve');
    assert.deepEqual(fake.seen.map((seen) => seen.url), ['/api/attention/reply%3Ax/resolve']);
    assert.equal(result.ok ? '' : result.problem.code, 'receiver_error');
  });
});

describe('receiverStatus', () => {
  const serve = (health: number, root: unknown) => {
    fake.handler = (request, response) => {
      if (request.url === '/healthz') sendJson(response, health, { ok: health === 200 });
      else sendJson(response, 200, root);
    };
  };

  test('reports a reachable receiver with its stack', async () => {
    serve(200, { stack: 'fastapi' });
    const status = await receiverStatus();
    assert.deepEqual(status, { reachable: true, stack: 'fastapi', address: new URL(fake.url).host });
  });

  test('reports a null stack when the root has no stack field', async () => {
    serve(200, { name: 'receiver' });
    assert.equal((await receiverStatus()).stack, null);
  });

  test('reports a null stack when the stack is not a string', async () => {
    serve(200, { stack: 3 });
    assert.equal((await receiverStatus()).stack, null);
  });

  test('reports a null stack when the root is not JSON', async () => {
    fake.handler = (request, response) => {
      if (request.url === '/healthz') sendJson(response, 200, {});
      else response.end('plain text');
    };
    const status = await receiverStatus();
    assert.deepEqual([status.reachable, status.stack], [true, null]);
  });

  test('reports a null stack when the root is an array', async () => {
    serve(200, ['express']);
    assert.equal((await receiverStatus()).stack, null);
  });

  test('reports unreachable when the health check fails', async () => {
    serve(503, { stack: 'gin' });
    assert.deepEqual(await receiverStatus(), { reachable: false, stack: null, address: new URL(fake.url).host });
  });

  test('reports unreachable when the connection is refused', async () => {
    const url = await closedPortUrl();
    process.env.RECEIVER_URL = url;
    assert.deepEqual(await receiverStatus(), { reachable: false, stack: null, address: new URL(url).host });
  });

  test('does not send the admin token to the health check', async () => {
    serve(200, { stack: 'express' });
    await receiverStatus();
    assert.deepEqual(fake.seen.map((seen) => [seen.url, seen.authorization]), [['/healthz', undefined], ['/', undefined]]);
  });

  test('does not follow a health check redirect', async () => {
    fake.handler = (_request, response) => {
      response.writeHead(302, { location: '/elsewhere' });
      response.end();
    };
    assert.equal((await receiverStatus()).reachable, false);
    assert.deepEqual(fake.seen.map((seen) => seen.url), ['/healthz']);
  });
});

describe('initial', () => {
  test('wraps a successful result as data with no problem', () => {
    assert.deepEqual(initial({ ok: true, data: { events: 1 } }), { data: { events: 1 }, problem: null });
  });

  test('wraps a failed result as a problem with no data', () => {
    const problem = { code: 'receiver_error', message: 'bad' };
    assert.deepEqual(initial({ ok: false, status: 502, problem }), { data: null, problem });
  });
});
