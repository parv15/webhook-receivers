'use client';

import Link from 'next/link';
import { useState } from 'react';
import { countLabel, formatTime } from '@/lib/format';
import { useLive } from '@/lib/live';
import { type Initial, LIST_LIMIT, type Message } from '@/lib/types';
import { LiveToggle } from './LiveToggle';
import { StatusPill } from './Pill';
import { Empty, Problem } from './Problem';

export function MessagesList({ initial }: { initial: Initial<{ messages: Message[] }> }) {
  const [paused, setPaused] = useState(false);
  const { data, problem } = useLive<{ messages: Message[] }>(`messages?limit=${LIST_LIMIT}`, initial, paused);
  const messages = data?.messages;

  return (
    <section className="band pad">
      <div className="section-title">
        <h2>{messages ? countLabel(messages.length, 'message', LIST_LIMIT) : 'Messages'}</h2>
        <LiveToggle paused={paused} onToggle={() => setPaused((value) => !value)} />
      </div>
      {problem && <Problem problem={problem} />}
      {messages && messages.length > 0 && (
        <div className="table-wrap">
          <table className="table stack">
            <caption className="sr-only">Messages, most recently updated first. Times are Eastern Time.</caption>
            <thead>
              <tr>
                <th scope="col">Message</th>
                <th scope="col">Status</th>
                <th scope="col">Channel</th>
                <th scope="col">Reason</th>
                <th scope="col">Updated (ET)</th>
              </tr>
            </thead>
            <tbody>
              {messages.map((message) => (
                <tr key={message.messageId}>
                  <td className="lead">
                    <Link href={`/messages/${message.messageId}`} className="mono-text id-link">
                      {message.messageId}
                    </Link>
                    {message.templateName && <span className="sub">{message.templateName}</span>}
                  </td>
                  <td data-label="Status">
                    <StatusPill status={message.status} />
                  </td>
                  <td data-label="Channel">{message.channel ?? <span className="faint">Not set</span>}</td>
                  <td data-label="Reason" className="wide">
                    {message.reasonCode ? (
                      <>
                        <span className="mono-text">{message.reasonCode}</span>
                        {message.reason && <span className="sub">{message.reason}</span>}
                      </>
                    ) : (
                      <span className="faint">None</span>
                    )}
                  </td>
                  <td className="when" data-label="Updated">
                    {formatTime(message.updatedAt)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {messages?.length === 0 && <Empty title="No messages yet">A message appears here after Sent delivers its first status event.</Empty>}
      {!messages && !problem && <Empty title="Loading messages">Fetching the latest messages from the receiver.</Empty>}
    </section>
  );
}
