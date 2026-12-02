import type { ReceiverEvent } from './types';

const TIME_ZONE = 'America/New_York';

const clock = new Intl.DateTimeFormat('en-US', {
  timeZone: TIME_ZONE,
  month: 'short',
  day: 'numeric',
  hour: 'numeric',
  minute: '2-digit',
  second: '2-digit',
});

export function formatTime(iso: string | null | undefined): string {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const parts: Record<string, string> = {};
  for (const part of clock.formatToParts(date)) parts[part.type] = part.value;
  return `${parts.month} ${parts.day}, ${parts.hour}:${parts.minute}:${parts.second} ${parts.dayPeriod}`;
}

export const formatCount = (value: number) => new Intl.NumberFormat('en-US').format(value);

export type Tone = 'good' | 'bad' | 'warn' | 'info' | 'plain';

export function statusTone(status: string | null | undefined): Tone {
  switch (status?.toUpperCase()) {
    case 'DELIVERED':
    case 'READ':
      return 'good';
    case 'FAILED':
    case 'BLOCKED':
      return 'bad';
    case 'FILTERED':
    case 'SCHEDULED':
      return 'warn';
    case 'ROUTED':
    case 'SENT':
      return 'info';
    default:
      return 'plain';
  }
}

const STACKS: Record<string, string> = { express: 'Express', fastapi: 'FastAPI', gin: 'Gin' };
export const stackLabel = (stack: string) => STACKS[stack] ?? stack;

const text = (value: unknown): string => (typeof value === 'string' ? value : '');
const join = (...parts: string[]) => parts.filter(Boolean).join(' \u00b7 ');

export function summarize(event: ReceiverEvent): string {
  const p = event.payload;
  switch (event.field) {
    case 'message':
      if (event.event === 'message.received') return join(text(p.inbound_number), text(p.text));
      return join(text(p.message_status).toUpperCase(), text(p.channel), text(p.reason_code));
    case 'templates':
      return join(text(p.template_name), text(p.status));
    case 'channel':
      return join(text(p.channel), text(p.status));
    case 'contact':
      return join(text(p.from), typeof p.opt_out === 'boolean' ? (p.opt_out ? 'opted out' : 'opted back in') : '');
    default:
      return '';
  }
}

export const eventLabel = (event: ReceiverEvent) => event.event ?? `${event.field} event`;

export function countLabel(count: number, noun: string, limit: number, plural = `${noun}s`): string {
  if (count >= limit) return `Latest ${formatCount(limit)} ${plural}`;
  return `${formatCount(count)} ${count === 1 ? noun : plural}`;
}
