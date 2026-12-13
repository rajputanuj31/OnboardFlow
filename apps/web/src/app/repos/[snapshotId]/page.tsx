import RepoProgress from '@/components/RepoProgress';

export default async function RepoPage({ params }: PageProps<'/repos/[snapshotId]'>) {
  const { snapshotId } = await params;
  return <RepoProgress snapshotId={snapshotId} />;
}
