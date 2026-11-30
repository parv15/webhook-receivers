import { statusTone, type Tone } from '@/lib/format';

export function Pill({ text, tone = 'plain', className = '' }: { text: string; tone?: Tone; className?: string }) {
  return <span className={`pill ${tone} ${className}`.trim()}>{text}</span>;
}

export function StatusPill({ status }: { status: string }) {
  return <Pill text={status} tone={statusTone(status)} />;
}
