import type { Metadata } from 'next';
import { redirect } from 'next/navigation';
import { SetupNotice } from '@/components/Guard';
import { LoginForm } from '@/components/LoginForm';
import { PageHead } from '@/components/Shell';
import { Brand } from '@/components/Brand';
import { sessionState } from '@/lib/session';

export const dynamic = 'force-dynamic';

export const metadata: Metadata = { title: 'Sign in' };

export default async function LoginPage() {
  const state = await sessionState();
  if (state === 'setup') return <SetupNotice />;
  if (state === 'signed-in') redirect('/');
  return (
    <>
      <header className="topbar">
        <div className="topbar-inner">
          <Brand />
        </div>
      </header>
      <main className="frame" id="main" style={{ minHeight: 'calc(100vh - 62px)' }}>
        <PageHead
          eyebrow="Dashboard"
          title={
            <>
              Sign in to see
              <br />
              your webhook data.
            </>
          }
          lede="Enter the dashboard password to read the events, messages, replies and opt outs your receiver has stored."
        />
        <LoginForm />
      </main>
    </>
  );
}
