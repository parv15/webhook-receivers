import Link from 'next/link';
import { Brand } from '@/components/Brand';

export default function NotFound() {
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
            <p className="eyebrow">Not found</p>
            <h1>There is nothing here.</h1>
            <p className="lede">
              The page or the message does not exist. Go back to the <Link href="/">overview</Link> or the <Link href="/messages">message list</Link>.
            </p>
          </div>
        </section>
      </main>
    </>
  );
}
