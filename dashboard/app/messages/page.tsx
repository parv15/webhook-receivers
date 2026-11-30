import type { Metadata } from 'next';
import { guard } from '@/components/Guard';
import { MessagesList } from '@/components/MessagesList';
import { PageHead, Shell } from '@/components/Shell';
import { initial, receiverGet } from '@/lib/receiver';
import { LIST_LIMIT, type Message } from '@/lib/types';

export const dynamic = 'force-dynamic';

export const metadata: Metadata = { title: 'Messages' };

export default async function MessagesPage() {
  const blocked = await guard();
  if (blocked) return blocked;

  const result = await receiverGet<{ messages: Message[] }>('messages', `?limit=${LIST_LIMIT}`);
  return (
    <Shell>
      <PageHead
        eyebrow="Messages"
        title={
          <>
            Where every message
            <br />
            stands right now.
          </>
        }
        lede="One row per message, built from its status events. Open a message to see each step and the reason when something failed."
      />
      <MessagesList initial={initial(result)} />
    </Shell>
  );
}
