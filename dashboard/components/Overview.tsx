'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';
import { type Attention, EVENT_FIELDS, type EventsPage, type Initial, type ReceiverStatus, type RefusedEntry, type Stats } from '@/lib/types';
import { countLabel, formatCount, formatTime, stackLabel } from '@/lib/format';
import { useEventFeed, useLive } from '@/lib/live';
import { EventsTable } from './EventsTable';
import { LiveToggle } from './LiveToggle';
import { PayloadDialog } from './PayloadDialog';
import { Pill } from './Pill';
import { Empty, Problem } from './Problem';
import { cssVars, RollButton } from './Roll';
import type { ReceiverEvent } from '@/lib/types';

export interface OverviewInitial {
  status: ReceiverStatus;
  stats: Initial<Stats>;
  events: Initial<EventsPage>;
  attention: Initial<Attention>;
  refused: Initial<{ refused: RefusedEntry[] }>;
}

const ADMIN_API: Record<string, { text: string; tone: 'bad' | 'warn' | 'plain' }> = {
  receiver_unauthorized: { text: 'Token rejected', tone: 'bad' },
  receiver_admin_disabled: { text: 'Turned off', tone: 'warn' },
};

export function Overview({ initial }: { initial: OverviewInitial }) {
  const router = useRouter();
  const [paused, setPaused] = useState(false);
  const [field, setField] = useState('');
  const [selected, setSelected] = useState<ReceiverEvent | null>(null);

  const newest: Initial<EventsPage> = {
    data: initial.events.data && { events: initial.events.data.events.slice(0, 1), nextBefore: null },
    problem: initial.events.problem,
  };
  const stats = useLive<Stats>('stats', initial.stats, paused);
  const last = useLive<EventsPage>('events?limit=1', newest, paused);
  const feed = useEventFeed(field, initial.events, paused);
  const attention = useLive<Attention>('attention?limit=1', initial.attention, paused);
  const refused = useLive<{ refused: RefusedEntry[] }>('refused', initial.refused, paused);

  const problem = stats.problem ?? last.problem ?? feed.problem;
  const unreachable = problem?.code === 'receiver_unreachable';
  const reachable = unreachable ? false : problem ? true : initial.status.reachable || stats.data !== null;
  const lastEvent = last.data?.events[0];

  const wasReachable = useRef(reachable);
  useEffect(() => {
    if (reachable && !wasReachable.current && !initial.status.stack) router.refresh();
    wasReachable.current = reachable;
  }, [reachable, initial.status.stack, router]);

  const fields = [...new Set([...EVENT_FIELDS, ...Object.keys(stats.data?.byField ?? {})])];
  const totals = [
    { label: 'Events', value: stats.data?.events },
    { label: 'Messages', value: stats.data?.messages },
    { label: 'Replies', value: stats.data?.replies },
    { label: 'Opt outs', value: stats.data?.optOuts },
  ];
  const admin = problem ? (ADMIN_API[problem.code] ?? { text: 'Unknown', tone: 'plain' as const }) : { text: 'Connected', tone: 'good' as const };

  return (
    <>
      <section className="band pad hero">
        <div className="rise" style={cssVars({ '--d': 0 })}>
          <p className="eyebrow">Overview</p>
          <h1>
            Every event your
            <br />
            receiver has stored.
          </h1>
          <p className="lede hero-lede">Totals, the state of the receiver and a live table of the webhook events Sent has delivered.</p>
        </div>
        <div className="card pad status-card rise" style={cssVars({ '--d': 2 })}>
          <h2 className="sr-only">Receiver status</h2>
          <dl className="status-list">
            <div>
              <dt>Receiver</dt>
              <dd>
                <Pill text={reachable ? 'Reachable' : 'Not reachable'} tone={reachable ? 'good' : 'bad'} className={reachable ? 'live' : ''} />
              </dd>
            </div>
            <div>
              <dt>Admin API</dt>
              <dd>
                <Pill text={admin.text} tone={admin.tone} />
              </dd>
            </div>
            <div>
              <dt>Stack</dt>
              <dd>{initial.status.stack ? stackLabel(initial.status.stack) : <span className="faint">Unknown</span>}</dd>
            </div>
            <div>
              <dt>Address</dt>
              <dd className="mono-text">{initial.status.address}</dd>
            </div>
            <div>
              <dt>Last event</dt>
              <dd>{lastEvent ? formatTime(lastEvent.receivedAt) : <span className="faint">{last.data ? 'No events yet' : 'Unknown'}</span>}</dd>
            </div>
          </dl>
        </div>
      </section>

      {problem && (
        <section className="band tight">
          <Problem problem={problem} />
        </section>
      )}

      <section className="band tight">
        <h2 className="sr-only">Totals</h2>
        <div className="stats">
          {totals.map(({ label, value }) => (
            <div className="stat" key={label}>
              <span>{value === undefined ? <em className="faint">n/a</em> : formatCount(value)}</span>
              <small>{label}</small>
            </div>
          ))}
        </div>
      </section>

      <section className="band tight">
        <h2 className="sr-only">Items to look at</h2>
        <div className="stats pair">
          <Link className="stat link" href="/attention">
            <span>{attention.data ? formatCount(attention.data.total) : <em className="faint">n/a</em>}</span>
            <small>Needs attention</small>
          </Link>
          <Link className="stat link" href="/refused">
            <span>{refused.data ? formatCount(refused.data.refused.length) : <em className="faint">n/a</em>}</span>
            <small>Refused deliveries</small>
          </Link>
        </div>
      </section>

      <section className="band pad">
        <div className="section-title">
          <h2>Events</h2>
          <LiveToggle paused={paused} onToggle={() => setPaused((value) => !value)} />
        </div>
        <fieldset className="tabs">
          <legend className="sr-only">Filter by event family</legend>
          {['', ...fields].map((name) => (
            <button key={name || 'all'} type="button" className={field === name ? 'on' : ''} aria-pressed={field === name} onClick={() => setField(name)}>
              {name || 'All'}
              {stats.data && <span className="count">{formatCount(name ? (stats.data.byField[name] ?? 0) : stats.data.events)}</span>}
            </button>
          ))}
        </fieldset>

        <div className="table-wrap">
          {feed.events.length > 0 ? (
            <EventsTable events={feed.events} onOpen={setSelected} />
          ) : feed.ready ? (
            <Empty title={field ? `No ${field} events yet` : 'No events yet'}>{field ? 'Choose All to see every family.' : 'Register the webhook with the register command, then send a test delivery from Sent.'}</Empty>
          ) : (
            <Empty title={problem ? 'Events are not available' : 'Loading events'}>{problem ? 'Fix the problem above and this table fills in by itself.' : 'Fetching the newest events from the receiver.'}</Empty>
          )}
        </div>

        {feed.events.length > 0 && (
          <div className="more">
            <span className="muted">
              {countLabel(feed.events.length, 'event', Number.POSITIVE_INFINITY)} shown{feed.exhausted ? ', no older events' : ''}
            </span>
            {!feed.exhausted && <RollButton className="btn-ghost" text={feed.loadingMore ? 'Loading' : 'Load older events'} disabled={feed.loadingMore} onClick={() => void feed.loadMore()} />}
          </div>
        )}
      </section>

      <PayloadDialog event={selected} onClose={() => setSelected(null)} />
    </>
  );
}
