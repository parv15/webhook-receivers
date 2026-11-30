import { mkdirSync } from 'node:fs';
import { dirname } from 'node:path';
import { DatabaseSync } from 'node:sqlite';

const SCHEMA = `
CREATE TABLE IF NOT EXISTS events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  id TEXT NOT NULL UNIQUE,
  field TEXT NOT NULL,
  event TEXT,
  message_id TEXT,
  event_timestamp TEXT NOT NULL,
  received_at TEXT NOT NULL,
  signature_version INTEGER NOT NULL,
  body TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_received_at ON events (received_at);
CREATE INDEX IF NOT EXISTS events_message_id ON events (message_id);
CREATE TABLE IF NOT EXISTS messages (
  message_id TEXT PRIMARY KEY,
  status TEXT NOT NULL,
  channel TEXT,
  template_name TEXT,
  reason_code TEXT,
  reason TEXT,
  scheduled_at TEXT,
  last_event_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS replies (
  message_id TEXT PRIMARY KEY,
  from_number TEXT NOT NULL,
  to_number TEXT,
  text TEXT,
  channel TEXT,
  compliance_keyword INTEGER NOT NULL,
  received_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS opt_outs (
  phone TEXT PRIMARY KEY,
  opted_out INTEGER NOT NULL,
  source TEXT,
  event_at TEXT NOT NULL
);
`;

export function openDatabase(path: string): DatabaseSync {
  mkdirSync(dirname(path), { recursive: true });
  const db = new DatabaseSync(path);
  db.exec('PRAGMA busy_timeout = 5000');
  db.exec('PRAGMA journal_mode = WAL');
  db.exec(SCHEMA);
  return db;
}

export function inTransaction<T>(db: DatabaseSync, work: () => T): T {
  db.exec('BEGIN IMMEDIATE');
  try {
    const result = work();
    db.exec('COMMIT');
    return result;
  } catch (error) {
    db.exec('ROLLBACK');
    throw error;
  }
}
