import assert from 'node:assert/strict';
import { afterEach, describe, test } from 'node:test';
import { adminToken, dashboardPassword, receiverUrl } from '@/lib/env';

const saved = { ...process.env };

afterEach(() => {
  for (const key of ['RECEIVER_URL', 'ADMIN_TOKEN', 'DASHBOARD_PASSWORD']) {
    if (saved[key] === undefined) delete process.env[key];
    else process.env[key] = saved[key];
  }
});

describe('receiverUrl', () => {
  test('defaults to localhost port 8000', () => {
    delete process.env.RECEIVER_URL;
    assert.equal(receiverUrl(), 'http://localhost:8000');
  });

  test('uses the default when the variable is blank', () => {
    process.env.RECEIVER_URL = '   ';
    assert.equal(receiverUrl(), 'http://localhost:8000');
  });

  test('trims surrounding whitespace', () => {
    process.env.RECEIVER_URL = '  http://receiver.test:9000  ';
    assert.equal(receiverUrl(), 'http://receiver.test:9000');
  });

  test('adds http when the scheme is missing', () => {
    process.env.RECEIVER_URL = 'receiver.test:9000';
    assert.equal(receiverUrl(), 'http://receiver.test:9000');
  });

  test('keeps an https scheme', () => {
    process.env.RECEIVER_URL = 'https://receiver.test';
    assert.equal(receiverUrl(), 'https://receiver.test');
  });

  test('accepts an upper case scheme', () => {
    process.env.RECEIVER_URL = 'HTTPS://receiver.test';
    assert.equal(receiverUrl(), 'HTTPS://receiver.test');
  });

  test('strips trailing slashes', () => {
    process.env.RECEIVER_URL = 'http://receiver.test///';
    assert.equal(receiverUrl(), 'http://receiver.test');
  });
});

describe('adminToken and dashboardPassword', () => {
  test('adminToken is empty when unset', () => {
    delete process.env.ADMIN_TOKEN;
    assert.equal(adminToken(), '');
  });

  test('adminToken returns the variable as given', () => {
    process.env.ADMIN_TOKEN = ' token-value ';
    assert.equal(adminToken(), ' token-value ');
  });

  test('dashboardPassword is empty when unset', () => {
    delete process.env.DASHBOARD_PASSWORD;
    assert.equal(dashboardPassword(), '');
  });

  test('dashboardPassword returns the variable as given', () => {
    process.env.DASHBOARD_PASSWORD = 'maple-street';
    assert.equal(dashboardPassword(), 'maple-street');
  });
});
