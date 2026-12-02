import type { Metadata } from 'next';
import { guard } from '@/components/Guard';
import { RefusedList } from '@/components/RefusedList';
import { PageHead, Shell } from '@/components/Shell';
import { initial, receiverGet } from '@/lib/receiver';
import type { RefusedEntry } from '@/lib/types';

export const dynamic = 'force-dynamic';

export const metadata: Metadata = { title: 'Refused deliveries' };

export default async function RefusedPage() {
  const blocked = await guard();
  if (blocked) return blocked;

  const result = await receiverGet<{ refused: RefusedEntry[] }>('refused');
  return (
    <Shell>
      <PageHead
        eyebrow="Refused"
        title="Refused deliveries"
        lede="Webhook deliveries that the receiver answered with an error, newest first. Each row shows which check refused it and what the request looked like, without the body or any secret."
      />
      <RefusedList initial={initial(result)} />
    </Shell>
  );
}
