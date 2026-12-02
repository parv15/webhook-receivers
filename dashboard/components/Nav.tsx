'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useEffect, useRef } from 'react';

const LINKS = [
  { href: '/', label: 'Overview' },
  { href: '/messages', label: 'Messages' },
  { href: '/replies', label: 'Replies' },
  { href: '/opt-outs', label: 'Opt outs' },
  { href: '/attention', label: 'Attention' },
  { href: '/refused', label: 'Refused' },
];

export function Nav() {
  const pathname = usePathname();
  const nav = useRef<HTMLElement>(null);

  // On a narrow screen the tabs scroll sideways, so bring the current one into view.
  // biome-ignore lint/correctness/useExhaustiveDependencies: the path decides which tab is current.
  useEffect(() => {
    const bar = nav.current;
    const current = bar?.querySelector<HTMLElement>('a[aria-current="page"]');
    if (!bar || !current) return;
    const from = bar.getBoundingClientRect();
    const to = current.getBoundingClientRect();
    bar.scrollLeft += to.left - from.left - (from.width - to.width) / 2;
  }, [pathname]);

  return (
    <nav ref={nav} className="nav-tabs" aria-label="Main">
      {LINKS.map(({ href, label }) => {
        const current = href === '/' ? pathname === '/' : pathname.startsWith(href);
        return (
          <Link key={href} href={href} className={current ? 'on' : ''} aria-current={current ? 'page' : undefined}>
            {label}
          </Link>
        );
      })}
    </nav>
  );
}
