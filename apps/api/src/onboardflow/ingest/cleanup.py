"""Free disk space: delete the files of snapshots nobody has used for a while.

A snapshot's checkout is the only large thing on disk. The catalogue (repo, commit, file
list) stays in Postgres, so an expired snapshot is downloaded again at the same commit as
soon as someone adds the repo, opens a thread on it or asks about it (`requeue`).
"""

from __future__ import annotations

import asyncio
import shutil
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from onboardflow.db.models import Snapshot, SnapshotStatus
from onboardflow.ingest.pipeline import INGEST_JOB, checkout_dir
from onboardflow.jobs import new_job
from onboardflow.settings import IngestSettings


async def expire_unused(
    sessions: async_sessionmaker[AsyncSession],
    settings: IngestSettings,
    now: datetime | None = None,
) -> list[uuid.UUID]:
    """Mark ready snapshots unused for `cleanup_after_days` as expired and delete their files
    (failed snapshots' leftover files too). Safe with several workers: the UPDATE claims each
    snapshot once. Returns the expired snapshot ids."""
    cutoff = (now or datetime.now(UTC)) - timedelta(days=settings.cleanup_after_days)
    async with sessions.begin() as session:
        expired = (
            await session.execute(
                update(Snapshot)
                .where(
                    Snapshot.status == SnapshotStatus.READY,
                    func.coalesce(Snapshot.last_used_at, Snapshot.created_at) < cutoff,
                )
                .values(status=SnapshotStatus.EXPIRED)
                .returning(Snapshot.id, Snapshot.repo_id, Snapshot.commit_sha)
            )
        ).all()
        failed = (
            await session.execute(
                select(Snapshot.repo_id, Snapshot.commit_sha).where(
                    Snapshot.status == SnapshotStatus.FAILED,
                    func.coalesce(Snapshot.finished_at, Snapshot.created_at) < cutoff,
                )
            )
        ).all()
    targets = [(r.repo_id, r.commit_sha) for r in [*expired, *failed]]
    await asyncio.to_thread(_remove, settings, targets)
    return [r.id for r in expired]


def _remove(settings: IngestSettings, targets: Iterable[tuple[uuid.UUID, str]]) -> None:
    for repo_id, commit_sha in targets:
        shutil.rmtree(checkout_dir(settings.data_dir, repo_id, commit_sha), ignore_errors=True)


async def requeue(
    session: AsyncSession,
    snapshot_id: uuid.UUID,
    max_attempts: int,
    from_statuses: Iterable[SnapshotStatus] = (SnapshotStatus.EXPIRED,),
) -> bool:
    """In the caller's transaction: move the snapshot back to `queued` and add an ingest job,
    if it is in one of `from_statuses`. Returns True if it was re-queued (exactly one caller
    wins under concurrency, so there is never a duplicate job)."""
    requeued = (
        await session.execute(
            update(Snapshot)
            .where(Snapshot.id == snapshot_id, Snapshot.status.in_(list(from_statuses)))
            .values(
                status=SnapshotStatus.QUEUED,
                error=None,
                progress_done=0,
                progress_total=0,
                finished_at=None,
                last_used_at=func.now(),
            )
            .returning(Snapshot.id)
        )
    ).scalar_one_or_none()
    if requeued is not None:
        session.add(new_job(INGEST_JOB, {"snapshot_id": str(snapshot_id)}, max_attempts))
    return requeued is not None


async def touch(session: AsyncSession, snapshot_id: uuid.UUID) -> None:
    """Record that the snapshot is in use (postpones its cleanup)."""
    await session.execute(
        update(Snapshot).where(Snapshot.id == snapshot_id).values(last_used_at=func.now())
    )
