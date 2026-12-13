'use client';

import { useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { AlertCircle, Check, RotateCcw } from 'lucide-react';
import { api, snapshotEventsUrl, type Snapshot, type SnapshotStatus } from '@/lib/api';
import { threadsChanged } from '@/lib/threads';

const STAGES: { status: SnapshotStatus; label: string }[] = [
  { status: 'queued', label: 'Waiting for a worker' },
  { status: 'cloning', label: 'Downloading the code' },
  { status: 'scanning', label: 'Cataloguing files' },
  { status: 'ready', label: 'Ready' },
];
const ORDER: SnapshotStatus[] = ['queued', 'cloning', 'scanning', 'ready'];

function stageState(current: SnapshotStatus, stage: SnapshotStatus): 'done' | 'active' | 'todo' {
  const at = ORDER.indexOf(current);
  const index = ORDER.indexOf(stage);
  if (current === 'ready' || index < at) return 'done';
  return index === at ? 'active' : 'todo';
}

export default function RepoProgress({ snapshotId }: { snapshotId: string }) {
  const router = useRouter();
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reconnecting, setReconnecting] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const opening = useRef(false);
  const retriedExpired = useRef(false);

  // Live status: the API streams the snapshot until it is ready, failed or expired.
  useEffect(() => {
    const source = new EventSource(snapshotEventsUrl(snapshotId));
    source.addEventListener('snapshot', (event) => {
      setReconnecting(false);
      const next = JSON.parse((event as MessageEvent<string>).data) as Snapshot;
      setSnapshot(next);
      if (['ready', 'failed', 'expired'].includes(next.status)) source.close();
    });
    source.addEventListener('error', (event) => {
      const data = (event as MessageEvent<string>).data;
      if (data) {
        source.close();
        setError('This repository snapshot no longer exists. Add the repository again.');
      } else {
        setReconnecting(true); // network drop: EventSource reconnects by itself
      }
    });
    return () => source.close();
  }, [snapshotId, attempt]);

  // Expired (files cleaned up after a while unused): download it again automatically.
  useEffect(() => {
    if (snapshot?.status !== 'expired' || retriedExpired.current) return;
    retriedExpired.current = true;
    api.retrySnapshot(snapshotId).then(
      () => setAttempt((n) => n + 1),
      (err: Error) => setError(err.message),
    );
  }, [snapshot?.status, snapshotId]);

  // Ready: open a thread on it.
  useEffect(() => {
    if (snapshot?.status !== 'ready' || opening.current) return;
    opening.current = true;
    api.createThread(snapshotId).then(
      (thread) => {
        threadsChanged();
        router.replace(`/threads/${thread.id}`);
      },
      (err: Error) => {
        opening.current = false;
        setError(err.message);
      },
    );
  }, [snapshot?.status, snapshotId, router]);

  const retry = async () => {
    setError(null);
    try {
      setSnapshot(await api.retrySnapshot(snapshotId));
      setAttempt((n) => n + 1);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Retry failed.');
    }
  };

  const status = snapshot?.status ?? 'queued';
  const failed = status === 'failed';
  const scanning = status === 'scanning' && (snapshot?.progress_total ?? 0) > 0;
  const percent = scanning
    ? Math.min(100, Math.round(((snapshot?.progress_done ?? 0) / (snapshot?.progress_total || 1)) * 100))
    : 0;

  return (
    <div className="flex-1 overflow-y-auto flex items-center justify-center p-6">
      <div className="rise w-full max-w-[440px]" data-testid="repo-progress">
        <p className="font-mono text-[11px] uppercase tracking-[0.22em] text-accent">
          {status === 'ready' ? 'Ready' : failed ? 'Download failed' : 'Preparing repository'}
        </p>
        <h2 className="mt-3 font-serif text-[34px] leading-tight text-ink break-words">
          {snapshot?.repo ?? 'Repository'}
        </h2>
        <p className="mt-1 h-4 font-mono text-[11.5px] text-faint">
          {snapshot ? `at commit ${snapshot.commit_sha.slice(0, 7)}` : ''}
        </p>

        <ol className="relative mt-9 space-y-5">
          <span className="absolute left-[9px] top-2 bottom-2 w-px bg-line" aria-hidden />
          {STAGES.map(({ status: stage, label }) => {
            const state = failed ? (stageState(status, stage) === 'done' ? 'done' : 'todo') : stageState(status, stage);
            return (
              <li key={stage} className="relative flex items-center gap-4 text-[14px]">
                <span
                  className={`relative z-10 flex h-[19px] w-[19px] items-center justify-center rounded-full border bg-canvas ${
                    state === 'done'
                      ? 'border-accent/60 text-accent'
                      : state === 'active'
                        ? 'border-accent text-accent'
                        : 'border-line-strong'
                  }`}
                >
                  {state === 'done' ? (
                    <Check className="h-3 w-3" strokeWidth={2.5} />
                  ) : state === 'active' ? (
                    <span className="h-1.5 w-1.5 rounded-full bg-accent animate-pulse" />
                  ) : null}
                </span>
                <span className={state === 'active' ? 'text-ink' : state === 'done' ? 'text-muted' : 'text-faint'}>
                  {label}
                </span>
                <span className="ml-auto font-mono text-[11.5px] text-faint">
                  {stage === 'scanning' && scanning && `${snapshot?.progress_done} / ${snapshot?.progress_total}`}
                  {stage === 'ready' && snapshot?.status === 'ready' && snapshot.indexed_file_count !== null &&
                    `${snapshot.indexed_file_count} files`}
                </span>
              </li>
            );
          })}
        </ol>

        <div className="mt-8 h-px overflow-hidden bg-line">
          {!failed && (
            <div
              className={`h-full bg-accent transition-all duration-500 ${scanning || status === 'ready' ? '' : 'animate-pulse'}`}
              style={{ width: scanning ? `${percent}%` : status === 'ready' ? '100%' : '25%' }}
            />
          )}
        </div>

        {status === 'expired' && (
          <p className="mt-5 text-[13px] text-muted">
            This repository&apos;s files were cleaned up after a while unused. Downloading them again…
          </p>
        )}
        {reconnecting && !failed && <p className="mt-5 text-[13px] text-faint">Connection lost, reconnecting…</p>}

        {(failed || error) && (
          <div className="mt-6 rounded-xl border border-danger/25 bg-danger/[0.06] p-4" role="alert">
            <div className="flex items-start gap-2.5">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-danger" />
              <span className="text-[13px] leading-relaxed text-ink-soft">
                {error ?? snapshot?.error ?? 'Downloading this repository failed.'}
              </span>
            </div>
            {failed && (
              <button
                type="button"
                onClick={() => void retry()}
                className="mt-3 ml-6.5 inline-flex items-center gap-1.5 rounded-md border border-line-strong bg-raised px-3 py-1.5 text-[12.5px] text-ink transition hover:border-accent/45"
              >
                <RotateCcw className="h-3.5 w-3.5" /> Try again
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
