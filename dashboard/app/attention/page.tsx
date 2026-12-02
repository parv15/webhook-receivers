import type { Metadata } from 'next';
import { AttentionList } from '@/components/AttentionList';
import { guard } from '@/components/Guard';
import { PageHead, Shell } from '@/components/Shell';
import { initial, receiverGet } from '@/lib/receiver';
import { type Attention, LIST_LIMIT } from '@/lib/types';

export const dynamic = 'force-dynamic';

export const metadata: Metadata = { title: 'Needs attention' };

export default async function AttentionPage() {
  const blocked = await guard();
  if (blocked) return blocked;

  const result = await receiverGet<Attention>('attention', `?limit=${LIST_LIMIT}`);
  return (
    <Shell>
      <PageHead
        eyebrow="Attention"
        title="Needs attention"
        lede="Messages that failed, were blocked or were filtered, and customer replies that are not STOP or HELP. Press Mark handled once you have dealt with an item. A newer failure of the same message brings it back."
      />
      <AttentionList initial={initial(result)} />
    </Shell>
  );
}
