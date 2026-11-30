import type { ReactNode } from 'react';
import { Brand } from './Brand';
import { Nav } from './Nav';
import { cssVars, RollButton } from './Roll';

export function Shell({ children }: { children: ReactNode }) {
  return (
    <>
      <header className="topbar">
        <div className="topbar-inner">
          <Brand />
          <Nav />
          <form method="post" action="/api/logout" className="signout">
            <RollButton type="submit" className="btn-ghost btn-sm" text="Sign out" />
          </form>
        </div>
      </header>
      <main className="frame" id="main">
        {children}
      </main>
    </>
  );
}

export function PageHead({ eyebrow, title, lede, children }: { eyebrow: string; title: ReactNode; lede: string; children?: ReactNode }) {
  return (
    <section className="band pad hero">
      <div className="rise" style={cssVars({ '--d': 0 })}>
        <p className="eyebrow">{eyebrow}</p>
        <h1>{title}</h1>
      </div>
      <div className="hero-side rise" style={cssVars({ '--d': 2 })}>
        <p className="lede">{lede}</p>
        {children}
      </div>
    </section>
  );
}
