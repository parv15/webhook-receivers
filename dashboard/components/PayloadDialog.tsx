'use client';

import Link from 'next/link';
import { useEffect, useRef } from 'react';
import { eventLabel, formatTime } from '@/lib/format';
import type { ReceiverEvent } from '@/lib/types';

export function PayloadDialog({ event, onClose }: { event: ReceiverEvent | null; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const node = dialog.current;
    if (!node) return;
    if (event && !node.open) node.showModal();
    if (!event && node.open) node.close();
  }, [event]);

  return (
    // biome-ignore lint/a11y/useKeyWithClickEvents: a click on the backdrop closes the dialog, Escape and the Close button do the same by keyboard
    <dialog ref={dialog} onClose={onClose} onClick={(e) => e.target === e.currentTarget && onClose()} aria-labelledby="payload-title">
      {event && (
        <>
          <div className="dialog-head">
            <div>
              <p className="eyebrow">{event.field} event</p>
              <h2 id="payload-title">{eventLabel(event)}</h2>
            </div>
            <button type="button" className="btn btn-ghost btn-sm" onClick={onClose}>
              Close
            </button>
          </div>
          <div className="dialog-body">
            <dl className="facts">
              <div>
                <dt>Received</dt>
                <dd>{formatTime(event.receivedAt)}</dd>
              </div>
              <div>
                <dt>Event time</dt>
                <dd>{formatTime(event.timestamp)}</dd>
              </div>
              <div>
                <dt>Event ID</dt>
                <dd className="mono">{event.id}</dd>
              </div>
              <div>
                <dt>Signature</dt>
                <dd>Version {event.signatureVersion}</dd>
              </div>
              {event.messageId && (
                <div className="wide">
                  <dt>Message</dt>
                  <dd className="mono">{event.field === 'message' && event.event !== 'message.received' ? <Link href={`/messages/${event.messageId}`}>{event.messageId}</Link> : event.messageId}</dd>
                </div>
              )}
            </dl>
            <p className="eyebrow payload-label">Payload</p>
            <pre className="payload">
              <code>{JSON.stringify(event.payload, null, 2)}</code>
            </pre>
          </div>
        </>
      )}
    </dialog>
  );
}
