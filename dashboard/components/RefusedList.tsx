'use client';

import { useState } from 'react';
import { formatBodyBytes, formatCount, formatSkew, formatTime, REFUSED_CODE_LIST, refusedExplanation } from '@/lib/format';
import { useLive } from '@/lib/live';
import type { Initial, RefusedEntry } from '@/lib/types';
import { LiveToggle } from './LiveToggle';
import { Pill } from './Pill';
import { Empty, Problem } from './Problem';

export function RefusedList({ initial }: { initial: Initial<{ refused: RefusedEntry[] }> }) {
  const [paused, setPaused] = useState(false);
  const { data, problem } = useLive<{ refused: RefusedEntry[] }>('refused', initial, paused);
  const refused = data?.refused;

  return (
    <>
      <section className="band pad">
        <div className="section-title">
          <h2>{refused ? `${formatCount(refused.length)} refused ${refused.length === 1 ? 'delivery' : 'deliveries'}` : 'Refused deliveries'}</h2>
          <LiveToggle paused={paused} onToggle={() => setPaused((value) => !value)} />
        </div>
        {problem && <Problem problem={problem} />}
        {refused && refused.length > 0 && (
          <div className="table-wrap">
            <table className="table stack">
              <caption className="sr-only">Refused webhook deliveries, newest first. Times are Eastern Time.</caption>
              <thead>
                <tr>
                  <th scope="col">Time (ET)</th>
                  <th scope="col">Code</th>
                  <th scope="col">Check</th>
                  <th scope="col">HTTP status</th>
                  <th scope="col">Version</th>
                  <th scope="col">Header names</th>
                  <th scope="col">Body</th>
                  <th scope="col">Clock skew</th>
                </tr>
              </thead>
              <tbody>
                {refused.map((entry, index) => (
                  // biome-ignore lint/suspicious/noArrayIndexKey: entries have no id and the same time and code can repeat
                  <tr key={`${index}-${entry.at}-${entry.code}`}>
                    <td className="when lead">{formatTime(entry.at)}</td>
                    <td className="wide text-cell">
                      <span className="mono-text">{entry.code}</span>
                      <span className="sub">{refusedExplanation(entry.code)}</span>
                    </td>
                    <td data-label="Check">{entry.check}</td>
                    <td data-label="HTTP status">
                      <Pill text={String(entry.status)} tone={entry.status >= 500 ? 'bad' : 'warn'} />
                    </td>
                    <td data-label="Version">{entry.version}</td>
                    <td data-label="Header names" className="wide">
                      {entry.headers.length > 0 ? <span className="mono-text">{entry.headers.join(', ')}</span> : <span className="faint">None</span>}
                    </td>
                    <td data-label="Body">{formatBodyBytes(entry.bodyBytes)}</td>
                    <td data-label="Clock skew">{formatSkew(entry.skewSeconds)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {refused?.length === 0 && <Empty title="No refused deliveries">The receiver has not refused a delivery since it started.</Empty>}
        {!refused && !problem && <Empty title="Loading refused deliveries">Fetching the list from the receiver.</Empty>}
      </section>

      <section className="band pad">
        <h2>What the codes mean</h2>
        <dl className="code-list">
          {REFUSED_CODE_LIST.map((code) => (
            <div key={code}>
              <dt className="mono-text">{code}</dt>
              <dd>{refusedExplanation(code)}</dd>
            </div>
          ))}
        </dl>
        <p className="muted">
          The file <code>docs/troubleshooting.md</code> in this repository explains how to fix each one. The receiver keeps the last 50 refusals in memory and clears them when it restarts. It stores no body, signature or header value.
        </p>
      </section>
    </>
  );
}
