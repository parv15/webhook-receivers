import { existsSync, readFileSync } from 'node:fs';

export interface Config {
  webhookSecret: string;
  adminToken: string;
  databasePath: string;
  retentionDays: number;
  port: number;
  alertWebhookUrl: string;
  alertRetryAttempts: number;
  alertBackoffMs: number;
  alertTimeoutMs: number;
}

const QUOTES = '\'"`';

function parseLine(raw: string): [string, string] | null {
  const line = raw.trim().replace(/^export /, '');
  if (line === '' || line.startsWith('#')) return null;
  const separator = line.indexOf('=');
  const key = separator < 0 ? '' : line.slice(0, separator).trim();
  if (key === '') return null;
  const value = line.slice(separator + 1).trim();
  const quote = value[0];
  if (quote !== undefined && QUOTES.includes(quote)) {
    const end = value.indexOf(quote, 1);
    if (end > 0) return [key, value.slice(1, end)];
  }
  return [key, (value.split('#')[0] ?? '').trim()];
}

export function loadEnvFile(): void {
  if (!existsSync('.env')) return;
  for (const raw of readFileSync('.env', 'utf8').split(/\r?\n/)) {
    const entry = parseLine(raw);
    if (entry && !(entry[0] in process.env)) process.env[entry[0]] = entry[1];
  }
}

function whole(
  name: string,
  value: string | undefined,
  fallback: number,
  min: number,
  max: number,
) {
  const text = value?.trim() ?? '';
  if (text === '') return fallback;
  const parsed = /^\d+$/.test(text) ? Number(text) : Number.NaN;
  if (!(parsed >= min && parsed <= max)) {
    throw new Error(`${name} must be a whole number from ${min} to ${max}.`);
  }
  return parsed;
}

const LOCAL_HOSTS = new Set(['localhost', '127.0.0.1', '[::1]']);

function alertUrl(value: string | undefined): string {
  const text = value?.trim() ?? '';
  if (text === '') return '';
  let url: URL;
  try {
    url = new URL(text);
  } catch {
    url = new URL('about:blank');
  }
  const allowed =
    /^[a-z]+:\/\/[^/]/i.test(text) &&
    url.hostname !== '' &&
    (url.protocol === 'https:' || (url.protocol === 'http:' && LOCAL_HOSTS.has(url.hostname)));
  if (!allowed) {
    throw new Error(
      'ALERT_WEBHOOK_URL must be an https:// address, or an http:// address on localhost.',
    );
  }
  return text;
}

export function loadConfig(): Config {
  loadEnvFile();
  const env = process.env;
  return {
    webhookSecret: env.SENT_DM_WEBHOOK_SECRET ?? '',
    adminToken: env.ADMIN_TOKEN ?? '',
    databasePath: env.DATABASE_PATH || './data/events.db',
    retentionDays: whole('RETENTION_DAYS', env.RETENTION_DAYS, 30, 0, 36500),
    port: whole('PORT', env.PORT, 3000, 1, 65535),
    alertWebhookUrl: alertUrl(env.ALERT_WEBHOOK_URL),
    alertRetryAttempts: whole('ALERT_RETRY_ATTEMPTS', env.ALERT_RETRY_ATTEMPTS, 5, 1, 20),
    alertBackoffMs: whole('ALERT_BACKOFF_MS', env.ALERT_BACKOFF_MS, 5000, 0, 3600000),
    alertTimeoutMs: whole('ALERT_TIMEOUT_MS', env.ALERT_TIMEOUT_MS, 10000, 100, 60000),
  };
}
