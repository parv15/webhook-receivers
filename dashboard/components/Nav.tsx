'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';

const LINKS = [
  { href: '/', label: 'Overview' },
  { href: '/messages', label: 'Messages' },
  { href: '/replies', label: 'Replies' },
  { href: '/opt-outs', label: 'Opt outs' },
];

export function Nav() {
  const pathname = usePathname();
  return (
    <nav className="nav-tabs" aria-label="Main">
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
