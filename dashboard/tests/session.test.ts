import assert from 'node:assert/strict';
import { createHmac, scryptSync } from 'node:crypto';
import { afterEach, beforeEach, describe, mock, test } from 'node:test';
import { clearedCookie, isSecure, isValidSession, SESSION_COOKIE, signIn } from '@/lib/session';
import { requestFrom, uniqueAddress } from './helpers';

const PASSWORD = 'maple-street-goods';
const savedPassword = process.env.DASHBOARD_PASSWORD;

beforeEach(() => {
  process.env.DASHBOARD_PASSWORD = PASSWORD;
});

afterEach(() => {
  mock.timers.reset();
  if (savedPassword === undefined) delete process.env.DASHBOARD_PASSWORD;
  else process.env.DASHBOARD_PASSWORD = savedPassword;
});

const sign = (password: string, expires: string) =>
  createHmac('sha256', scryptSync(password, 'dashboard-session-key', 32)).update(`dashboard-session:${expires}`).digest('base64url');
const cookieValue = (setCookie: string) => setCookie.slice(setCookie.indexOf('=') + 1, setCookie.indexOf(';'));
const issue = (address = uniqueAddress()) => {
  const result = signIn(requestFrom(address), PASSWORD);
  assert.equal(result.ok, true);
  return result.ok ? result.cookie : '';
};

describe('isValidSession', () => {
  test('accepts a cookie issued by signIn', () => {
    assert.equal(isValidSession(cookieValue(issue())), true);
  });

  test('rejects every cookie when no dashboard password is set', () => {
    const value = cookieValue(issue());
    delete process.env.DASHBOARD_PASSWORD;
    assert.equal(isValidSession(value), false);
  });

  test('rejects a missing cookie', () => {
    assert.equal(isValidSession(undefined), false);
    assert.equal(isValidSession(''), false);
  });

  test('rejects a value without a signature', () => {
    assert.equal(isValidSession(`${Date.now() + 60_000}`), false);
    assert.equal(isValidSession(`${Date.now() + 60_000}.`), false);
  });

  test('rejects a value with a non numeric expiry', () => {
    assert.equal(isValidSession(`soon.${sign(PASSWORD, 'soon')}`), false);
  });

  test('rejects an expired cookie with a correct signature', () => {
    const expires = String(Date.now() - 1000);
    assert.equal(isValidSession(`${expires}.${sign(PASSWORD, expires)}`), false);
  });

  test('rejects a forged signature', () => {
    const expires = String(Date.now() + 60_000);
    assert.equal(isValidSession(`${expires}.${sign(PASSWORD, expires).replace(/.$/, 'A')}x`), false);
  });

  test('rejects a signature made with another password', () => {
    const expires = String(Date.now() + 60_000);
    assert.equal(isValidSession(`${expires}.${sign('another-password', expires)}`), false);
  });

  test('rejects a valid signature attached to a later expiry', () => {
    const expires = String(Date.now() + 60_000);
    const later = String(Date.now() + 120_000);
    assert.equal(isValidSession(`${later}.${sign(PASSWORD, expires)}`), false);
  });

  test('accepts a signed cookie that expires in the future', () => {
    const expires = String(Date.now() + 60_000);
    assert.equal(isValidSession(`${expires}.${sign(PASSWORD, expires)}`), true);
  });

  test('stops accepting a cookie once twelve hours have passed', () => {
    mock.timers.enable({ apis: ['Date'], now: 1_800_000_000_000 });
    const value = cookieValue(issue());
    const [expires] = value.split('.');
    assert.equal(Number(expires), 1_800_000_000_000 + 12 * 60 * 60 * 1000);
    mock.timers.tick(12 * 60 * 60 * 1000 - 1);
    assert.equal(isValidSession(value), true);
    mock.timers.tick(1);
    assert.equal(isValidSession(value), false);
  });
});

describe('signIn', () => {
  test('rejects a wrong password with 401', () => {
    const result = signIn(requestFrom(uniqueAddress()), 'wrong');
    assert.deepEqual(result, { ok: false, status: 401, error: 'That password is not right.' });
  });

  test('rejects every password with 401 when none is configured', () => {
    delete process.env.DASHBOARD_PASSWORD;
    const result = signIn(requestFrom(uniqueAddress()), '');
    assert.equal(result.ok, false);
    assert.equal(result.ok ? 0 : result.status, 401);
  });

  test('answers 429 after five failures even with the right password', () => {
    const address = uniqueAddress();
    for (let i = 0; i < 5; i++) assert.equal(signIn(requestFrom(address), 'wrong').ok, false);
    const result = signIn(requestFrom(address), PASSWORD);
    assert.equal(result.ok, false);
    assert.equal(result.ok ? 0 : result.status, 429);
  });

  test('still answers 401 on the fifth failure', () => {
    const address = uniqueAddress();
    const statuses: number[] = [];
    for (let i = 0; i < 5; i++) {
      const result = signIn(requestFrom(address), 'wrong');
      statuses.push(result.ok ? 200 : result.status);
    }
    assert.deepEqual(statuses, [401, 401, 401, 401, 401]);
  });

  test('keeps the failure count separate for each client address', () => {
    const blocked = uniqueAddress();
    for (let i = 0; i < 5; i++) signIn(requestFrom(blocked), 'wrong');
    assert.equal(signIn(requestFrom(uniqueAddress()), PASSWORD).ok, true);
  });

  test('keys the counter on the last x-forwarded-for entry', () => {
    const proxy = uniqueAddress();
    for (let i = 0; i < 5; i++) signIn(requestFrom(`198.51.100.${i}, ${proxy}`), 'wrong');
    const sameProxy = signIn(requestFrom(`198.51.100.99, ${proxy}`), PASSWORD);
    assert.equal(sameProxy.ok, false);
    assert.equal(sameProxy.ok ? 0 : sameProxy.status, 429);
    assert.equal(signIn(requestFrom(`${proxy}, 198.51.100.77`), PASSWORD).ok, true);
  });

  test('falls back to x-real-ip when there is no x-forwarded-for', () => {
    const address = uniqueAddress();
    const make = () => new Request('http://dashboard.test/api/login', { headers: { 'x-real-ip': address } });
    for (let i = 0; i < 5; i++) signIn(make(), 'wrong');
    const result = signIn(make(), PASSWORD);
    assert.equal(result.ok ? 0 : result.status, 429);
  });

  test('shares one counter for requests with no address headers', () => {
    const make = () => new Request('http://dashboard.test/api/login');
    for (let i = 0; i < 5; i++) signIn(make(), 'wrong');
    const result = signIn(make(), PASSWORD);
    assert.equal(result.ok ? 0 : result.status, 429);
    assert.equal(signIn(requestFrom(uniqueAddress()), PASSWORD).ok, true);
  });

  test('forgets failures once the five minute window has passed', () => {
    mock.timers.enable({ apis: ['Date'], now: 1_800_000_000_000 });
    const address = uniqueAddress();
    for (let i = 0; i < 5; i++) signIn(requestFrom(address), 'wrong');
    assert.equal(signIn(requestFrom(address), PASSWORD).ok, false);
    mock.timers.tick(5 * 60_000 - 1);
    assert.equal(signIn(requestFrom(address), PASSWORD).ok, false);
    mock.timers.tick(1);
    assert.equal(signIn(requestFrom(address), PASSWORD).ok, true);
  });

  test('does not extend the window when more failures arrive', () => {
    mock.timers.enable({ apis: ['Date'], now: 1_800_000_000_000 });
    const address = uniqueAddress();
    signIn(requestFrom(address), 'wrong');
    mock.timers.tick(4 * 60_000);
    for (let i = 0; i < 4; i++) signIn(requestFrom(address), 'wrong');
    mock.timers.tick(60_000);
    assert.equal(signIn(requestFrom(address), PASSWORD).ok, true);
  });

  test('clears the failure count after a successful sign in', () => {
    const address = uniqueAddress();
    for (let i = 0; i < 4; i++) signIn(requestFrom(address), 'wrong');
    assert.equal(signIn(requestFrom(address), PASSWORD).ok, true);
    for (let i = 0; i < 4; i++) assert.equal(signIn(requestFrom(address), 'wrong').ok, false);
    assert.equal(signIn(requestFrom(address), PASSWORD).ok, true);
  });

  test('sets HttpOnly, SameSite=Lax, Path=/ and a 43200 second Max-Age on the cookie', () => {
    const cookie = issue();
    assert.ok(cookie.startsWith(`${SESSION_COOKIE}=`));
    assert.match(cookie, /; Path=\//);
    assert.match(cookie, /; HttpOnly/);
    assert.match(cookie, /; SameSite=Lax/);
    assert.match(cookie, /; Max-Age=43200$/);
  });

  test('omits Secure on a plain http request', () => {
    assert.doesNotMatch(issue(), /Secure/);
  });

  test('adds Secure when the request url is https', () => {
    const result = signIn(requestFrom(uniqueAddress(), 'https://dashboard.test/api/login'), PASSWORD);
    assert.ok(result.ok && /; Secure$/.test(result.cookie));
  });

  test('adds Secure when the first x-forwarded-proto value is https', () => {
    const request = requestFrom(uniqueAddress(), 'http://dashboard.test/api/login', { headers: { 'x-forwarded-proto': 'https, http' } });
    const result = signIn(request, PASSWORD);
    assert.ok(result.ok && /; Secure$/.test(result.cookie));
  });
});

describe('isSecure', () => {
  test('is true for an https url', () => {
    assert.equal(isSecure(new Request('https://dashboard.test/')), true);
  });

  test('is false for an http url', () => {
    assert.equal(isSecure(new Request('http://dashboard.test/')), false);
  });

  test('is true when x-forwarded-proto is https', () => {
    assert.equal(isSecure(new Request('http://dashboard.test/', { headers: { 'x-forwarded-proto': ' https ' } })), true);
  });

  test('is false when https appears only after the first x-forwarded-proto value', () => {
    assert.equal(isSecure(new Request('http://dashboard.test/', { headers: { 'x-forwarded-proto': 'http, https' } })), false);
  });
});

describe('clearedCookie', () => {
  test('expires the session cookie immediately', () => {
    assert.equal(clearedCookie(false), `${SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0`);
  });

  test('adds Secure when asked', () => {
    assert.equal(clearedCookie(true), `${SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0; Secure`);
  });
});
