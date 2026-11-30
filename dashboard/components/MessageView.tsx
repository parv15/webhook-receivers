'use client';

import Link from 'next/link';
import { useState } from 'react';
import { eventLabel, formatTime, statusTone, summarize } from '@/lib/format';
import { useLive } from '@/lib/live';
import type { Initial, Message, MessageDetail, ReceiverEvent } from '@/lib/types';
import { LiveToggle } from './LiveToggle';
import { PayloadDialog } from './PayloadDialog';
import { StatusPill } from './Pill';
import { Empty, Problem } from './Problem';

export function MessageView({ id, initial }: { id: string; initial: Initial<MessageDetail> }) {
  const [paused, setPaused] = useState(false);
  const [selected, setSelected] = useState<ReceiverEvent | null>(null);
  const { data, problem } = useLive<MessageDetail>(`messages/${id}`, initial, paused);
  const message = data?.message;

  return (
    <>
      <section className="band pad hero detail-head">
        <div className="rise">
          <p className="eyebrow">
            <Link href="/messages" className="crumb">
              Messages
            </Link>
          </p>
          <h1 className="id-title">{id}</h1>
        </div>
        <div className="hero-side rise">
          {message && <StatusPill status={message.status} />}
          <p className="lede">The current state is built from the status events below. A newer event on another channel replaces an older failure.</p>
        </div>
      </section>

      {problem && (
        <section className="band tight">
          <Problem problem={problem} />
        </section>
      )}

      <section className="band split wide detail-split">
        <div className="pane">
          <div className="section-title">
            <h2>Timeline</h2>
            <LiveToggle paused={paused} onToggle={() => setPaused((value) => !value)} />
          </div>
          {data && data.events.length > 0 && (
            <ol className="timeline">
              {data.events.map((event) => {
                const status = typeof event.payload.message_status === 'string' ? event.payload.message_status.toUpperCase() : null;
                const detail = summarize(event);
                return (
                  <li key={event.seq} className={`step ${statusTone(status)}`}>
                    <span className="node" aria-hidden="true" />
                    <div className="step-body">
                      <div className="step-top">
                        <strong>{status ?? eventLabel(event)}</strong>
                        <span className="muted">{formatTime(event.timestamp)}</span>
                      </div>
                      <span className="mono-text sub">{eventLabel(event)}</span>
                      {detail && <span className="step-detail">{detail}</span>}
                      <button type="button" className="btn btn-ghost btn-sm" onClick={() => setSelected(event)}>
                        View payload
                      </button>
                    </div>
                  </li>
                );
              })}
            </ol>
          )}
          {data?.events.length === 0 && <Empty title="No events stored">Events older than the retention period are deleted. The current state stays.</Empty>}
          {!data && !problem && <Empty title="Loading message">Fetching the events from the receiver.</Empty>}
        </div>

        <aside className="panel">
          <div className="feed-card projection">
            <p className="eyebrow">Current state</p>
            {message ? <Projection message={message} /> : <p className="muted">Not loaded yet.</p>}
          </div>
        </aside>
      </section>

      <PayloadDialog event={selected} onClose={() => setSelected(null)} />
    </>
  );
}

function Projection({ message }: { message: Message }) {
  const rows: [string, string | null, boolean?][] = [
    ['Status', message.status],
    ['Channel', message.channel],
    ['Template', message.templateName, true],
    ['Reason code', message.reasonCode, true],
    ['Reason', message.reason],
    ['Scheduled for', message.scheduledAt ? formatTime(message.scheduledAt) : null],
    ['Last event', formatTime(message.lastEventAt)],
    ['Updated', formatTime(message.updatedAt)],
  ];
  return (
    <dl className="projection-list">
      {rows.map(([label, value, mono]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd className={mono ? 'mono-text' : ''}>{value ?? <span className="faint">None</span>}</dd>
        </div>
      ))}
    </dl>
  );
}
