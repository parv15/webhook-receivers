import type { DatabaseSync } from 'node:sqlite';

const HOUR_MS = 60 * 60 * 1000;

export function pruneEvents(db: DatabaseSync, days: number): void {
  const cutoff = new Date(Date.now() - days * 24 * HOUR_MS).toISOString();
  db.prepare('DELETE FROM events WHERE received_at < ?').run(cutoff);
}

export function startRetention(db: DatabaseSync, days: number): NodeJS.Timeout | null {
  if (days <= 0) return null;
  const run = () => {
    try {
      pruneEvents(db, days);
    } catch (error) {
      console.error('Retention failed:', error);
    }
  };
  run();
  return setInterval(run, HOUR_MS).unref();
}
