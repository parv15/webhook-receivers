import { chmodSync, existsSync, readFileSync, writeFileSync } from 'node:fs';
import Sent from '@sentdm/sentdm';
import { loadEnvFile } from './config.ts';

const ENV_FILE = '.env';
const SECRET_NAME = 'SENT_DM_WEBHOOK_SECRET';
const SECRET_LINE = new RegExp(`^\\s*(export\\s+)?${SECRET_NAME}\\s*=`);
const TEST_EVENT_TYPE = 'message.delivered';

class CliError extends Error {}

function client(): Sent {
  const apiKey = process.env.SENT_DM_API_KEY ?? '';
  if (apiKey === '') throw new CliError('SENT_DM_API_KEY is not set. Add it to .env first.');
  return new Sent({ apiKey });
}

async function api<T>(work: () => Promise<T>): Promise<T> {
  try {
    return await work();
  } catch (error) {
    if (error instanceof Sent.APIConnectionError) {
      throw new CliError('Could not reach the Sent API.');
    }
    if (error instanceof Sent.APIError) {
      if (error.status === 401 || error.status === 403) {
        throw new CliError('Sent rejected the API key. Check SENT_DM_API_KEY.');
      }
      const detail = (error.error as { error?: { message?: unknown } } | undefined)?.error?.message;
      const reason = typeof detail === 'string' && detail !== '' ? `: ${detail}` : '.';
      throw new CliError(`Sent returned an error (status ${error.status})${reason}`);
    }
    throw error;
  }
}

function saveSecret(secret: string): void {
  const line = `${SECRET_NAME}=${secret}`;
  const current = existsSync(ENV_FILE) ? readFileSync(ENV_FILE, 'utf8').replace(/\n+$/, '') : '';
  const lines = current === '' ? [] : current.split('\n');
  const next = lines.map((entry) => (SECRET_LINE.test(entry) ? line : entry));
  if (!lines.some((entry) => SECRET_LINE.test(entry))) next.push(line);
  writeFileSync(ENV_FILE, `${next.join('\n')}\n`, { mode: 0o600 });
  chmodSync(ENV_FILE, 0o600);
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
  if (!address?.startsWith('https://')) throw new CliError('The address must start with https://.');
  const eventTypes = events
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean);
  if (eventTypes.length === 0) throw new CliError('--events needs at least one event type.');
  const url = `${address.replace(/\/+$/, '')}/webhooks/sent`;
  const sent = client();
  const response = await api(() =>
    sent.webhooks.create({
      display_name: 'Webhook receiver',
      endpoint_url: url,
      event_types: eventTypes,
    }),
  );
  const secret = response.data?.signing_secret;
  if (!secret) throw new CliError('Sent did not return a signing secret.');
  try {
    saveSecret(secret);
  } catch (error) {
    const reason = error instanceof Error ? error.message : String(error);
    throw new CliError(
      `The webhook was created at ${url}, but .env could not be written: ${reason}. Rotate its signing secret in the Sent dashboard and set ${SECRET_NAME} yourself.`,
    );
  }
  console.log(`Webhook registered: ${url}`);
  console.log(`The signing secret was saved to .env as ${SECRET_NAME}.`);
}

async function sendTest(): Promise<void> {
  const sent = client();
  const hooks = await api(async () => {
    const found = [];
    for await (const hook of sent.webhooks.list()) found.push(hook);
    return found;
  });
  let latest: (typeof hooks)[number] | undefined;
  let latestTime = 0;
  for (const hook of hooks) {
    const createdAt = Date.parse(hook.created_at ?? '') || 0;
    if (hook.id && (!latest || createdAt > latestTime)) {
      latest = hook;
      latestTime = createdAt;
    }
  }
  if (!latest?.id)
    throw new CliError('No webhook is registered yet. Run the register command first.');
  const id = latest.id;
  const result = await api(() => sent.webhooks.test(id, { event_type: TEST_EVENT_TYPE }));
  const data = result.data;
  if (!data) throw new CliError('Sent did not return a test result.');
  const url = latest.endpoint_url ?? '';
  if (data.success !== true) {
    throw new CliError(
      [`The test delivery to ${url} failed.`, data.message].filter(Boolean).join(' '),
    );
  }
  console.log([`Test delivery sent to ${url}.`, data.message].filter(Boolean).join(' '));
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
