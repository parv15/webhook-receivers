'use client';

import { cssVars, RollButton } from '@/components/Roll';

export default function ErrorPage({ reset }: { error: Error; reset: () => void }) {
  return (
    <main className="frame" id="main" style={{ minHeight: '100vh' }}>
      <section className="band pad">
        <div className="setup-card card pad rise" style={cssVars({ '--d': 0 })}>
          <p className="eyebrow">Error</p>
          <h1>Something went wrong.</h1>
          <p className="lede">The dashboard could not show this page. Try again, and check the dashboard logs if it keeps happening.</p>
          <div className="nav">
            <span />
            <RollButton className="btn-primary" text="Try again" onClick={reset} />
          </div>
        </div>
      </section>
    </main>
  );
}
