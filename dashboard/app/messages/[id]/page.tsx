import type { Metadata } from 'next';
import { notFound } from 'next/navigation';
import { guard } from '@/components/Guard';
import { MessageView } from '@/components/MessageView';
import { Shell } from '@/components/Shell';
import { initial, receiverGet } from '@/lib/receiver';
import { MESSAGE_ID_PATTERN, type MessageDetail } from '@/lib/types';

export const dynamic = 'force-dynamic';

export const metadata: Metadata = { title: 'Message' };

export default async function MessagePage({ params }: { params: Promise<{ id: string }> }) {
  const blocked = await guard();
  if (blocked) return blocked;

  const { id } = await params;
  if (!MESSAGE_ID_PATTERN.test(id)) notFound();

  const result = await receiverGet<MessageDetail>(`messages/${id}`);
  if (!result.ok && result.status === 404) notFound();
  return (
    <Shell>
      <MessageView id={id} initial={initial(result)} />
    </Shell>
  );
}
