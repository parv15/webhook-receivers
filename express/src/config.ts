import { existsSync } from 'node:fs';

export interface Config {
  webhookSecret: string;
  adminToken: string;
  databasePath: string;
  retentionDays: number;
  port: number;
}

export function loadEnvFile(): void {
  if (existsSync('.env')) process.loadEnvFile('.env');
}

function integer(value: string | undefined, fallback: number): number {
  if (value === undefined || value.trim() === '') return fallback;
  const parsed = Number(value);
  if (!Number.isInteger(parsed) || parsed < 0) throw new Error(`Invalid number: ${value}`);
  return parsed;
}

export function loadConfig(): Config {
  loadEnvFile();
  const env = process.env;
  return {
    webhookSecret: env.SENT_DM_WEBHOOK_SECRET ?? '',
    adminToken: env.ADMIN_TOKEN ?? '',
    databasePath: env.DATABASE_PATH || './data/events.db',
    retentionDays: integer(env.RETENTION_DAYS, 30),
    port: integer(env.PORT, 3000),
  };
}
