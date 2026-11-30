import { createApp } from './app.ts';
import { loadConfig } from './config.ts';
import { openDatabase } from './db.ts';
import { startRetention } from './retention.ts';

const config = loadConfig();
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
