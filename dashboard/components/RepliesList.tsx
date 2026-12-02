'use client';

import { useState } from 'react';
import { countLabel, formatTime } from '@/lib/format';
import { useLive } from '@/lib/live';
import { type Initial, LIST_LIMIT, type Reply } from '@/lib/types';
import { LiveToggle } from './LiveToggle';
import { Pill } from './Pill';
import { Empty, Problem } from './Problem';

export function RepliesList({ initial }: { initial: Initial<{ replies: Reply[] }> }) {
  const [paused, setPaused] = useState(false);
  const { data, problem } = useLive<{ replies: Reply[] }>(`replies?limit=${LIST_LIMIT}`, initial, paused);
  const replies = data?.replies;

  return (
    <section className="band pad">
      <div className="section-title">
        <h2>{replies ? countLabel(replies.length, 'reply', LIST_LIMIT, 'replies') : 'Replies'}</h2>
        <LiveToggle paused={paused} onToggle={() => setPaused((value) => !value)} />
      </div>
      {problem && <Problem problem={problem} />}
      {replies && replies.length > 0 && (
        <div className="table-wrap">
          <table className="table stack">
            <caption className="sr-only">Replies from customers, newest first. Times are Eastern Time.</caption>
            <thead>
              <tr>
                <th scope="col">From</th>
                <th scope="col">Reply</th>
                <th scope="col">Flag</th>
                <th scope="col">Channel</th>
                <th scope="col">Received (ET)</th>
              </tr>
            </thead>
            <tbody>
              {replies.map((reply) => (
                <tr key={reply.messageId}>
                  <td className="lead">
                    <span className="mono-text">{reply.from}</span>
                    {reply.to && <span className="sub">To {reply.to}</span>}
                  </td>
                  <td className="wide text-cell">{reply.text ? <q>{reply.text}</q> : <span className="faint">No text</span>}</td>
                  <td data-label="Flag">{reply.complianceKeyword ? <Pill text="Compliance keyword" tone="info" /> : <span className="faint">None</span>}</td>
                  <td data-label="Channel">{reply.channel ?? <span className="faint">Not set</span>}</td>
                  <td className="when" data-label="Received">
                    {formatTime(reply.receivedAt)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {replies?.length === 0 && <Empty title="No replies yet">Customer replies show up here as soon as Sent delivers them.</Empty>}
      {!replies && !problem && <Empty title="Loading replies">Fetching the latest replies from the receiver.</Empty>}
    </section>
  );
}
