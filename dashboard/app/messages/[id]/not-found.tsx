import Link from 'next/link';
import { Shell } from '@/components/Shell';

export default function MessageNotFound() {
  return (
    <Shell>
      <section className="band pad">
        <div className="setup-card card pad">
          <p className="eyebrow">Not found</p>
          <h1>The receiver has no such message.</h1>
          <p className="lede">
            A message is stored when its first status event arrives, and the id has to match exactly. Go back to the <Link href="/messages">message list</Link>.
          </p>
        </div>
      </section>
    </Shell>
  );
}
