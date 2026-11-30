import Link from 'next/link';
import { eventLabel, formatTime, summarize } from '@/lib/format';
import type { ReceiverEvent } from '@/lib/types';
import { Pill } from './Pill';

export function EventsTable({ events, onOpen }: { events: ReceiverEvent[]; onOpen: (event: ReceiverEvent) => void }) {
  return (
    <table className="table stack">
      <caption className="sr-only">Stored webhook events, newest first. Times are Eastern Time.</caption>
      <thead>
        <tr>
          <th scope="col">Event</th>
          <th scope="col">Details</th>
          <th scope="col">Message</th>
          <th scope="col">Received (ET)</th>
          <th scope="col">
            <span className="sr-only">Payload</span>
          </th>
        </tr>
      </thead>
      <tbody>
        {events.map((event) => {
          const detail = summarize(event);
          const linked = event.messageId !== null && event.field === 'message' && event.event !== 'message.received';
          return (
            <tr key={event.seq}>
              <td className="lead">
                <div className="event-cell">
                  <Pill text={event.field} />
                  <span className="mono-text">{eventLabel(event)}</span>
                </div>
              </td>
              <td className="wide clip">{detail || <span className="faint">No summary</span>}</td>
              <td className="hide-sm mono-text clip">
                {event.messageId ? linked ? <Link href={`/messages/${event.messageId}`}>{event.messageId}</Link> : event.messageId : <span className="faint">None</span>}
              </td>
              <td className="when" data-label="Received">
                {formatTime(event.receivedAt)}
              </td>
              <td className="act-cell">
                <button type="button" className="btn btn-ghost btn-sm" onClick={() => onOpen(event)} aria-label={`View payload of ${eventLabel(event)}, received ${formatTime(event.receivedAt)}`}>
                  Payload
                </button>
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
