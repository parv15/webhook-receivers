import { redirect } from 'next/navigation';
import type { ReactNode } from 'react';
import { sessionState } from '@/lib/session';
import { Brand } from './Brand';

export function SetupNotice() {
  return (
    <>
      <header className="topbar">
        <div className="topbar-inner">
          <Brand />
        </div>
      </header>
      <main className="frame" id="main" style={{ minHeight: 'calc(100vh - 62px)' }}>
        <section className="band pad">
          <div className="setup-card card pad">
            <p className="eyebrow">Setup</p>
            <h1>Set a dashboard password.</h1>
            <p className="lede">
              The dashboard shows phone numbers and message text, so it stays locked until <code>DASHBOARD_PASSWORD</code> is set. Add it to the environment or to <code>.env</code> and restart the dashboard.
            </p>
          </div>
        </section>
      </main>
    </>
  );
}

export async function guard(): Promise<ReactNode | null> {
  const state = await sessionState();
  if (state === 'setup') return <SetupNotice />;
  if (state === 'signed-out') redirect('/login');
  return null;
}
