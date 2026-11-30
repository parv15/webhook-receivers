import { createApp } from './app.ts';
import { loadConfig } from './config.ts';
import { openDatabase } from './db.ts';
import { startRetention } from './retention.ts';

const config = loadConfig();
if (config.webhookSecret === '') {
  console.warn(
    'SENT_DM_WEBHOOK_SECRET is not set. The webhook route answers 503 until you run the register command and restart.',
  );
}
if (config.adminToken === '') {
  console.warn('ADMIN_TOKEN is not set. The admin API and the dashboard stay switched off.');
}
const db = openDatabase(config.databasePath);
startRetention(db, config.retentionDays);

const server = createApp(config, db).listen(config.port, () => {
  console.log(`Webhook receiver listening on port ${config.port}`);
});

function shutdown() {
  server.close(() => {
    db.close();
    process.exit(0);
  });
  setTimeout(() => process.exit(0), 5000).unref();
}
process.on('SIGTERM', shutdown);
process.on('SIGINT', shutdown);
