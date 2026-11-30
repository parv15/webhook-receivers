import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import Sent from '@sentdm/sentdm';
import { loadEnvFile } from './config.ts';

const ENV_FILE = '.env';
const SECRET_NAME = 'SENT_DM_WEBHOOK_SECRET';
const TEST_EVENT_TYPE = 'message.delivered';

class CliError extends Error {}

function client(): Sent {
  const apiKey = process.env.SENT_DM_API_KEY ?? '';
  if (apiKey === '') throw new CliError('SENT_DM_API_KEY is not set. Add it to .env first.');
  return new Sent({ apiKey });
}

function saveSecret(secret: string): void {
  const line = `${SECRET_NAME}=${secret}`;
  const current = existsSync(ENV_FILE) ? readFileSync(ENV_FILE, 'utf8') : '';
  const lines = current === '' ? [] : current.replace(/\n$/, '').split('\n');
  const index = lines.findIndex((entry) => entry.startsWith(`${SECRET_NAME}=`));
  if (index >= 0) lines[index] = line;
  else lines.push(line);
  writeFileSync(ENV_FILE, `${lines.join('\n')}\n`, { mode: 0o600 });
}

async function register(args: string[]): Promise<void> {
  let address: string | undefined;
  let events = 'message,contact,templates,channel';
  for (let i = 0; i < args.length; i++) {
    const arg = args[i] as string;
    if (arg === '--events') events = args[++i] ?? '';
    else if (arg.startsWith('--events=')) events = arg.slice('--events='.length);
    else address = arg;
  }
  if (!address?.startsWith('https://')) {
    throw new CliError('Give the public address as https://..., for example https://example.com.');
  }
  const eventTypes = events
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean);
  if (eventTypes.length === 0) throw new CliError('--events needs at least one event type.');
  const url = `${address.replace(/\/+$/, '')}/webhooks/sent`;
  const response = await client().webhooks.create({
    display_name: 'Webhook receiver',
    endpoint_url: url,
    event_types: eventTypes,
  });
  const secret = response.data?.signing_secret;
  if (!secret) throw new CliError('Sent did not return a signing secret.');
  saveSecret(secret);
  console.log(`Webhook registered: ${url}`);
  console.log(`The signing secret was saved to .env as ${SECRET_NAME}.`);
}

async function sendTest(): Promise<void> {
  const sent = client();
  let latest: { id: string; createdAt: string; url: string } | undefined;
  for await (const hook of sent.webhooks.list()) {
    const createdAt = hook.created_at ?? '';
    if (hook.id && (!latest || createdAt > latest.createdAt)) {
      latest = { id: hook.id, createdAt, url: hook.endpoint_url ?? '' };
    }
  }
  if (!latest) throw new CliError('No webhook is registered. Run the register command first.');
  const result = await sent.webhooks.test(latest.id, { event_type: TEST_EVENT_TYPE });
  const data = result.data;
  if (!data) throw new CliError('Sent did not return a test result.');
  const outcome = data.success ? 'succeeded' : 'failed';
  console.log(
    `Test delivery to ${latest.url} ${outcome}.${data.message ? ` ${data.message}` : ''}`,
  );
  if (!data.success) process.exitCode = 1;
}

async function main(): Promise<void> {
  loadEnvFile();
  const [command, ...args] = process.argv.slice(2);
  if (command === 'register') await register(args);
  else if (command === 'test') await sendTest();
  else throw new CliError('Usage: register <https address> [--events a,b] or test.');
}

main().catch((error: unknown) => {
  console.error(error instanceof Error ? error.message : String(error));
  process.exit(1);
});
