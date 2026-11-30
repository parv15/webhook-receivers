import type { Metadata } from 'next';
import { guard } from '@/components/Guard';
import { OptOutsList } from '@/components/OptOutsList';
import { PageHead, Shell } from '@/components/Shell';
import { initial, receiverGet } from '@/lib/receiver';
import { LIST_LIMIT, type OptOut } from '@/lib/types';

export const dynamic = 'force-dynamic';

export const metadata: Metadata = { title: 'Opt outs' };

export default async function OptOutsPage() {
  const blocked = await guard();
  if (blocked) return blocked;

  const result = await receiverGet<{ optOuts: OptOut[] }>('opt-outs', `?limit=${LIST_LIMIT}`);
  return (
    <Shell>
      <PageHead
        eyebrow="Opt outs"
        title={
          <>
            Who asked you
            <br />
            to stop texting.
          </>
        }
        lede="The latest choice of each contact. A contact who texts START after STOP shows as opted back in."
      />
      <OptOutsList initial={initial(result)} />
    </Shell>
  );
}
