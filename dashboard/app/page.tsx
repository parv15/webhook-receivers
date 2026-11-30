import { guard } from '@/components/Guard';
import { Overview } from '@/components/Overview';
import { Shell } from '@/components/Shell';
import { initial, receiverGet, receiverStatus } from '@/lib/receiver';
import type { EventsPage, Stats } from '@/lib/types';

export const dynamic = 'force-dynamic';

export default async function OverviewPage() {
  const blocked = await guard();
  if (blocked) return blocked;

  const [status, stats, events] = await Promise.all([receiverStatus(), receiverGet<Stats>('stats'), receiverGet<EventsPage>('events', '?limit=50')]);
  return (
    <Shell>
      <Overview initial={{ status, stats: initial(stats), events: initial(events) }} />
    </Shell>
  );
}
