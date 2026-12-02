'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import type { EventsPage, Initial, Problem, ReceiverEvent } from './types';

const POLL_MS = 5000;
const PAGE_SIZE = 50;

export type Fetched<T> = { ok: true; data: T } | { ok: false; problem: Problem };

export async function fetchReceiver<T>(path: string, method: 'GET' | 'POST' = 'GET'): Promise<Fetched<T>> {
  try {
    const response = await fetch(`/api/receiver/${path}`, { method, cache: 'no-store' });
    const body: unknown = await response.json().catch(() => null);
    const record = typeof body === 'object' && body !== null ? (body as Record<string, unknown>) : null;
    if (response.ok && record) return { ok: true, data: record as T };
    if (record?.code === 'session_required') window.location.assign('/login');
    return {
      ok: false,
      problem: {
        code: typeof record?.code === 'string' ? record.code : 'dashboard_error',
        message: typeof record?.error === 'string' ? record.error : 'The dashboard sent back an answer it could not read.',
      },
    };
  } catch {
    return { ok: false, problem: { code: 'dashboard_unreachable', message: 'The dashboard did not answer. Check your connection and that the dashboard is still running.' } };
  }
}

function usePollingTimer(paused: boolean, refresh: () => void) {
  useEffect(() => {
    if (paused) return;
    const tick = () => {
      if (!document.hidden) refresh();
    };
    const timer = setInterval(tick, POLL_MS);
    document.addEventListener('visibilitychange', tick);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', tick);
    };
  }, [paused, refresh]);
}

export function useLive<T>(path: string, initial: Initial<T>, paused: boolean) {
  const [state, setState] = useState(initial);
  const latest = useRef(0);

  const refresh = useCallback(async () => {
    const ticket = ++latest.current;
    const result = await fetchReceiver<T>(path);
    if (ticket !== latest.current) return;
    setState((previous) => (result.ok ? { data: result.data, problem: null } : { data: previous.data, problem: result.problem }));
  }, [path]);

  usePollingTimer(paused, refresh);
  return state;
}

interface Feed {
  field: string;
  events: ReceiverEvent[];
  exhausted: boolean;
  ready: boolean;
}

const feedQuery = (field: string, extra = '') => `events?limit=${PAGE_SIZE}${field ? `&field=${encodeURIComponent(field)}` : ''}${extra}`;

function merge(current: ReceiverEvent[], incoming: ReceiverEvent[]): ReceiverEvent[] {
  const bySeq = new Map(current.map((event) => [event.seq, event]));
  for (const event of incoming) bySeq.set(event.seq, event);
  return [...bySeq.values()].sort((a, b) => b.seq - a.seq);
}

export function useEventFeed(field: string, initial: Initial<EventsPage>, paused: boolean) {
  const [feed, setFeed] = useState<Feed>({
    field,
    events: initial.data?.events ?? [],
    exhausted: initial.data ? initial.data.nextBefore === null : false,
    ready: initial.data !== null,
  });
  const [problem, setProblem] = useState(initial.problem);
  const [loadingMore, setLoadingMore] = useState(false);
  const active = useRef(field);
  const skipFirstFetch = useRef(initial.data !== null);

  if (feed.field !== field) setFeed({ field, events: [], exhausted: false, ready: false });
  const view = feed.field === field ? feed : { field, events: [], exhausted: false, ready: false };

  const refresh = useCallback(async () => {
    const result = await fetchReceiver<EventsPage>(feedQuery(field));
    if (active.current !== field) return;
    if (!result.ok) {
      setProblem(result.problem);
      return;
    }
    setProblem(null);
    setFeed((previous) => {
      if (previous.field !== field) return previous;
      const events = merge(previous.events, result.data.events);
      const oldest = events.at(-1)?.seq;
      const exhausted = !previous.ready ? result.data.nextBefore === null : result.data.nextBefore !== null && result.data.nextBefore === oldest ? false : previous.exhausted;
      return { field, events, exhausted, ready: true };
    });
  }, [field]);

  useEffect(() => {
    active.current = field;
    if (skipFirstFetch.current) {
      skipFirstFetch.current = false;
      return;
    }
    void refresh();
  }, [field, refresh]);

  usePollingTimer(paused, refresh);

  const oldest = view.events.at(-1)?.seq;
  const loadMore = useCallback(async () => {
    if (oldest === undefined) return;
    setLoadingMore(true);
    const result = await fetchReceiver<EventsPage>(feedQuery(field, `&before=${oldest}`));
    setLoadingMore(false);
    if (active.current !== field) return;
    if (!result.ok) {
      setProblem(result.problem);
      return;
    }
    setProblem(null);
    setFeed((previous) => (previous.field !== field ? previous : { ...previous, events: merge(previous.events, result.data.events), exhausted: result.data.nextBefore === null }));
  }, [field, oldest]);

  return { events: view.events, ready: view.ready, exhausted: view.exhausted, loadingMore, problem, loadMore };
}
