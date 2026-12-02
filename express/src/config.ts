import { existsSync, readFileSync } from 'node:fs';

export interface Config {
  webhookSecret: string;
  adminToken: string;
  databasePath: string;
  retentionDays: number;
  port: number;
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

export function loadConfig(): Config {
  loadEnvFile();
  const env = process.env;
  return {
    webhookSecret: env.SENT_DM_WEBHOOK_SECRET ?? '',
    adminToken: env.ADMIN_TOKEN ?? '',
    databasePath: env.DATABASE_PATH || './data/events.db',
    retentionDays: whole('RETENTION_DAYS', env.RETENTION_DAYS, 30, 0, 36500),
    port: whole('PORT', env.PORT, 3000, 1, 65535),
  };
}
