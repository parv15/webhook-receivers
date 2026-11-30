import type { Metadata } from 'next';
import { guard } from '@/components/Guard';
import { RepliesList } from '@/components/RepliesList';
import { PageHead, Shell } from '@/components/Shell';
import { initial, receiverGet } from '@/lib/receiver';
import { LIST_LIMIT, type Reply } from '@/lib/types';

export const dynamic = 'force-dynamic';

export const metadata: Metadata = { title: 'Replies' };

export default async function RepliesPage() {
  const blocked = await guard();
  if (blocked) return blocked;

  const result = await receiverGet<{ replies: Reply[] }>('replies', `?limit=${LIST_LIMIT}`);
  return (
    <Shell>
      <PageHead
        eyebrow="Replies"
        title={
          <>
            What customers
            <br />
            wrote back.
          </>
        }
        lede="Inbound texts in the order they arrived. Replies that match a compliance keyword such as STOP or HELP are flagged. Sent answers those keywords itself."
      />
      <RepliesList initial={initial(result)} />
    </Shell>
  );
}
