import ThreadView from '@/components/ThreadView';

export default async function ThreadPage({ params }: PageProps<'/threads/[threadId]'>) {
  const { threadId } = await params;
  return <ThreadView key={threadId} threadId={threadId} />;
}
