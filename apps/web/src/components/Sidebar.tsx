'use client';

import { useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { Plus, X } from 'lucide-react';
import { api, type Thread } from '@/lib/api';
import { onThreadsChanged } from '@/lib/threads';
import KeySettings from './KeySettings';

export default function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();
  const [threads, setThreads] = useState<Thread[] | null>(null);
  const [failed, setFailed] = useState(false);

  const load = useCallback(async () => {
    try {
      setThreads(await api.threads());
      setFailed(false);
    } catch {
      setFailed(true); // keep showing what we had
    }
  }, []);

  useEffect(() => {
    const initial = setTimeout(load, 0);
    const unsubscribe = onThreadsChanged(load);
    return () => {
      clearTimeout(initial);
      unsubscribe();
    };
  }, [load]);

  return (
    <aside className="w-full h-full flex flex-col bg-surface/80 border-r border-line backdrop-blur-xl">
      <div className="px-5 pt-6 pb-5 flex items-start justify-between">
        <Link href="/" onClick={onNavigate} className="group">
          <div className="font-serif text-[23px] leading-none text-ink tracking-tight">
            Onboard<span className="italic text-accent">Flow</span>
          </div>
          <div className="mt-1.5 font-mono text-[10.5px] text-faint tracking-wide">
            code answers, cited to the line
          </div>
        </Link>
        {onNavigate && (
          <button
            onClick={onNavigate}
            className="md:hidden p-1 text-faint hover:text-ink rounded-md"
            aria-label="Close menu"
          >
            <X className="w-4 h-4" />
          </button>
        )}
      </div>

      <div className="px-3">
        <Link
          href="/"
          onClick={onNavigate}
          className={`flex items-center gap-2 px-3 py-2 rounded-lg border text-[13px] transition-colors ${
            pathname === '/'
              ? 'border-accent/35 bg-accent/[0.06] text-ink'
              : 'border-line-strong bg-raised/60 text-ink-soft hover:text-ink hover:border-accent/35'
          }`}
        >
          <Plus className="w-3.5 h-3.5 text-accent" />
          New repository
        </Link>
      </div>

      <nav className="flex-1 overflow-y-auto px-3 pt-7 pb-3" aria-label="Your threads">
        <div className="px-3 pb-2 text-[10.5px] font-medium uppercase tracking-[0.16em] text-faint">
          Threads
        </div>
        {failed && threads === null && (
          <div className="px-3 py-2 text-[12px] text-faint">Couldn&apos;t load your threads.</div>
        )}
        {threads !== null && threads.length === 0 && (
          <div className="px-3 py-2 text-[12px] leading-relaxed text-faint">
            Your conversations will appear here.
          </div>
        )}
        <ul className="space-y-0.5">
          {threads?.map((thread) => {
            const active = pathname === `/threads/${thread.id}`;
            return (
              <li key={thread.id}>
                <Link
                  href={`/threads/${thread.id}`}
                  onClick={onNavigate}
                  className={`relative block px-3 py-2 rounded-md transition-colors ${
                    active ? 'bg-white/[0.045]' : 'hover:bg-white/[0.025]'
                  }`}
                >
                  {active && (
                    <span className="absolute left-0 top-2 bottom-2 w-[2px] rounded-full bg-accent" />
                  )}
                  <div className={`text-[13px] truncate ${active ? 'text-ink' : 'text-ink-soft'}`}>
                    {thread.title || 'Untitled thread'}
                  </div>
                  <div className="mt-0.5 font-mono text-[10.5px] text-faint truncate">{thread.repo}</div>
                </Link>
              </li>
            );
          })}
        </ul>
      </nav>

      <KeySettings />
    </aside>
  );
}
