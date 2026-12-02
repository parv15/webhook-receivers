import { guard } from '@/components/Guard';
import { Overview } from '@/components/Overview';
import { Shell } from '@/components/Shell';
import { initial, receiverGet, receiverStatus } from '@/lib/receiver';
import type { Attention, EventsPage, RefusedEntry, Stats } from '@/lib/types';

export const dynamic = 'force-dynamic';

export default async function OverviewPage() {
  const blocked = await guard();
  if (blocked) return blocked;

  const [status, stats, events, attention, refused] = await Promise.all([
    receiverStatus(),
    receiverGet<Stats>('stats'),
    receiverGet<EventsPage>('events', '?limit=50'),
    receiverGet<Attention>('attention', '?limit=1'),
    receiverGet<{ refused: RefusedEntry[] }>('refused'),
  ]);
  return (
    <Shell>
      <Overview initial={{ status, stats: initial(stats), events: initial(events), attention: initial(attention), refused: initial(refused) }} />
    </Shell>
  );
}
