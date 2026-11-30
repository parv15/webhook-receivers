'use client';

import { useState } from 'react';
import { countLabel, formatTime } from '@/lib/format';
import { useLive } from '@/lib/live';
import { type Initial, LIST_LIMIT, type OptOut } from '@/lib/types';
import { LiveToggle } from './LiveToggle';
import { Pill } from './Pill';
import { Empty, Problem } from './Problem';

export function OptOutsList({ initial }: { initial: Initial<{ optOuts: OptOut[] }> }) {
  const [paused, setPaused] = useState(false);
  const { data, problem } = useLive<{ optOuts: OptOut[] }>(`opt-outs?limit=${LIST_LIMIT}`, initial, paused);
  const optOuts = data?.optOuts;

  return (
    <section className="band pad">
      <div className="section-title">
        <h2>{optOuts ? countLabel(optOuts.length, 'opt out', LIST_LIMIT) : 'Opt outs'}</h2>
        <LiveToggle paused={paused} onToggle={() => setPaused((value) => !value)} />
      </div>
      {problem && <Problem problem={problem} />}
      {optOuts && optOuts.length > 0 && (
        <div className="table-wrap">
          <table className="table stack">
            <caption className="sr-only">Contacts and their latest opt out state, newest first. Times are Eastern Time.</caption>
            <thead>
              <tr>
                <th scope="col">Phone</th>
                <th scope="col">State</th>
                <th scope="col">Source</th>
                <th scope="col">Changed (ET)</th>
              </tr>
            </thead>
            <tbody>
              {optOuts.map((entry) => (
                <tr key={entry.phone}>
                  <td className="lead mono-text">{entry.phone}</td>
                  <td data-label="State">
                    <Pill text={entry.optedOut ? 'Opted out' : 'Opted back in'} tone={entry.optedOut ? 'bad' : 'good'} />
                  </td>
                  <td data-label="Source" className="mono-text">
                    {entry.source ?? <span className="faint">Not set</span>}
                  </td>
                  <td className="when" data-label="Changed">
                    {formatTime(entry.eventAt)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {optOuts?.length === 0 && <Empty title="No opt outs yet">A contact appears here when it replies with a stop keyword or changes its choice.</Empty>}
      {!optOuts && !problem && <Empty title="Loading opt outs">Fetching the latest opt outs from the receiver.</Empty>}
    </section>
  );
}
