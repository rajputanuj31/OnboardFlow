'use client';

import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import {
  AlertCircle,
  ArrowRight,
  ArrowUp,
  ArrowUpRight,
  ChevronRight,
  FileText,
  GitCommitHorizontal,
  Loader2,
  Plus,
  Square,
} from 'lucide-react';
import { api, errorFrom, postQuestion, type Message, type ThreadDetail } from '@/lib/api';
import { fileUrl, type CitationContext } from '@/lib/citations';
import { asAnswerEvent, type AnswerEvent, type ToolArgs } from '@/lib/events';
import { readSse } from '@/lib/sse';
import { threadsChanged } from '@/lib/threads';
import Answer from './Answer';
import ToolSteps, { type Step } from './ToolSteps';

const SUGGESTIONS = [
  'What are the main entry points, and how does a request flow through them?',
  'How do I run the tests?',
  'Where is configuration loaded, and what can be configured?',
];

const STAGE_LABEL: Record<string, string> = {
  starting: 'Starting…',
  routing: 'Reading your question…',
  thinking: 'Searching the code…',
  writing: 'Writing the answer…',
};

interface Live {
  question: string;
  steps: Step[];
  text: string;
  stage: string;
  notes: string[];
}

interface Notice {
  message: string;
  status?: number; // HTTP status when the request itself was refused
}

function applyEvent(live: Live, event: AnswerEvent): Live {
  switch (event.type) {
    case 'status':
      return { ...live, stage: event.stage };
    case 'tool_call':
      return {
        ...live,
        stage: 'thinking',
        steps: [
          ...live.steps,
          { id: event.id, name: event.name, args: event.args, repeat: event.repeat, done: !!event.repeat },
        ],
      };
    case 'tool_result':
      return {
        ...live,
        steps: live.steps.map((step) =>
          step.id === event.id
            ? { ...step, done: true, error: event.error, truncated: event.truncated, paths: event.paths }
            : step,
        ),
      };
    case 'token':
      return { ...live, stage: 'writing', text: live.text + event.text };
    case 'answer_reset':
      return { ...live, text: '' };
    case 'note':
      return { ...live, notes: [...live.notes, event.text] };
    default:
      return live;
  }
}

/** Steps saved with an answer (the API returns them from the stored tool trace). */
function savedSteps(message: Message): Step[] {
  return message.steps.map((step, index) => ({
    id: `${message.id}-${index}`,
    name: step.name,
    args: step.args as ToolArgs,
    repeat: step.repeat,
    error: step.error,
    truncated: step.truncated,
    done: true,
  }));
}

function filesFrom(steps: Step[]): string[] {
  return steps.flatMap((step) => (step.name === 'read_file' && step.paths ? step.paths : []));
}

const STATUS_BADGE: Record<string, { text: string; tone: string }> = {
  partial: { text: 'Partial answer · search budget ran out', tone: 'text-accent border-accent/30 bg-accent/[0.06]' },
  cancelled: { text: 'Stopped', tone: 'text-muted border-line-strong bg-white/[0.03]' },
  error: { text: 'Failed', tone: 'text-danger border-danger/30 bg-danger/[0.06]' },
};

function MessageMeta({ message }: { message: Message }) {
  const parts: string[] = [];
  if (message.tool_calls) parts.push(`${message.tool_calls} tool calls`);
  if (message.latency_ms) parts.push(`${(message.latency_ms / 1000).toFixed(1)}s`);
  if (message.cost_usd) parts.push(`$${message.cost_usd.toFixed(4)}`);
  if (parts.length === 0) return null;
  return <span className="font-mono text-[11px] text-faint">{parts.join('  ·  ')}</span>;
}

function Sources({ files, ctx }: { files: string[]; ctx: CitationContext }) {
  if (files.length === 0) return null;
  return (
    <div data-testid="sources">
      <div className="mb-2 text-[10.5px] font-medium uppercase tracking-[0.16em] text-faint">Sources</div>
      <div className="flex flex-wrap gap-1.5">
        {files.map((path) => {
          const url = fileUrl(ctx, path);
          return url ? (
            <a
              key={path}
              href={url}
              target="_blank"
              rel="noopener noreferrer"
              className="group inline-flex items-center gap-1.5 rounded-md border border-line bg-surface px-2 py-1 font-mono text-[11px] text-muted transition hover:border-accent/40 hover:text-ink"
            >
              <FileText className="h-3 w-3 text-faint group-hover:text-accent" />
              {path}
            </a>
          ) : null;
        })}
      </div>
    </div>
  );
}

function StepsToggle({
  steps,
  ctx,
  meta,
}: {
  steps: Step[];
  ctx: CitationContext;
  meta: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-3">
        {steps.length > 0 ? (
          <button
            type="button"
            onClick={() => setOpen(!open)}
            aria-expanded={open}
            className="inline-flex items-center gap-1 text-[12px] text-muted transition hover:text-ink"
          >
            <ChevronRight className={`h-3.5 w-3.5 transition-transform ${open ? 'rotate-90' : ''}`} />
            {steps.length} search steps
          </button>
        ) : (
          <span />
        )}
        {meta}
      </div>
      {open && (
        <div className="mt-4 rounded-xl border border-line bg-surface/60 px-4 py-3.5">
          <ToolSteps steps={steps} ctx={ctx} />
        </div>
      )}
    </div>
  );
}

function Question({ text }: { text: string }) {
  return (
    <div className="rise flex justify-end">
      <div className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-md border border-line-strong bg-raised px-4 py-2.5 text-[15px] leading-relaxed text-ink">
        {text}
      </div>
    </div>
  );
}

export default function ThreadView({ threadId }: { threadId: string }) {
  const router = useRouter();
  const [thread, setThread] = useState<ThreadDetail | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [live, setLive] = useState<Live | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [input, setInput] = useState('');
  const [newThreadBusy, setNewThreadBusy] = useState(false);
  const controller = useRef<AbortController | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const composer = useRef<HTMLTextAreaElement>(null);

  const grow = (el: HTMLTextAreaElement) => {
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 192)}px`;
  };

  const reload = useCallback(async () => {
    try {
      setThread(await api.thread(threadId));
      setLoadError(null);
    } catch (err) {
      const status = (err as { status?: number }).status;
      setLoadError(
        status === 404
          ? 'This thread does not exist, or it was started in another browser (threads are private to the browser that created them).'
          : err instanceof Error
            ? err.message
            : 'Could not load this thread.',
      );
    }
  }, [threadId]);

  useEffect(() => {
    const initial = setTimeout(() => void reload(), 0);
    return () => {
      clearTimeout(initial);
      controller.current?.abort();
    };
  }, [reload]);

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [thread?.messages.length, live?.text, live?.steps.length, notice]);

  const ctx = useMemo<CitationContext>(
    () => ({ repo: thread?.repo ?? '', commitSha: thread?.commit_sha ?? '' }),
    [thread?.repo, thread?.commit_sha],
  );

  const ask = async (question: string) => {
    const content = question.trim();
    if (!content || live) return;
    setNotice(null);
    setInput('');
    if (composer.current) composer.current.style.height = 'auto';
    let current: Live = { question: content, steps: [], text: '', stage: 'starting', notes: [] };
    setLive(current);
    const abort = new AbortController();
    controller.current = abort;
    let finished = false;
    let stopped = false;
    try {
      const response = await postQuestion(threadId, content, abort.signal);
      if (!response.ok || !response.body) {
        const error = await errorFrom(response);
        setNotice({ message: error.message, status: error.status });
        setInput(content);
        finished = true;
        return;
      }
      for await (const raw of readSse(response.body)) {
        const event = asAnswerEvent(raw);
        if (!event) continue;
        if (event.type === 'error') {
          setNotice({ message: event.message });
          finished = true;
        } else if (event.type === 'done') {
          finished = true;
        } else {
          current = applyEvent(current, event);
          setLive(current);
        }
      }
      if (!finished) setNotice({ message: 'The connection dropped before the answer finished.' });
    } catch (err) {
      if (abort.signal.aborted) {
        stopped = true;
      } else {
        setNotice({
          message:
            err instanceof TypeError
              ? 'Could not reach the server. Check your connection and try again.'
              : 'The connection dropped before the answer finished.',
        });
      }
    } finally {
      controller.current = null;
      // The server saved whatever was produced (even a stopped or failed answer): show its copy.
      if (stopped) await new Promise((resolve) => setTimeout(resolve, 400));
      await reload();
      setLive(null);
      threadsChanged();
    }
  };

  const stop = () => controller.current?.abort();

  const submit = (e: FormEvent) => {
    e.preventDefault();
    void ask(input);
  };

  const newThread = async () => {
    if (!thread) return;
    setNewThreadBusy(true);
    try {
      const created = await api.createThread(thread.snapshot_id);
      threadsChanged();
      router.push(`/threads/${created.id}`);
    } catch (err) {
      setNotice({ message: err instanceof Error ? err.message : 'Could not start a new thread.' });
      setNewThreadBusy(false);
    }
  };

  if (loadError) {
    return (
      <div className="flex flex-1 items-center justify-center p-6">
        <div className="max-w-md text-center">
          <p className="font-serif text-[26px] text-ink">Can&apos;t open this thread</p>
          <p className="mt-3 text-[14px] leading-relaxed text-muted" role="alert">{loadError}</p>
          <Link href="/" className="mt-6 inline-flex items-center gap-1.5 text-[13px] text-accent hover:text-accent-strong">
            Add a repository <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </div>
      </div>
    );
  }
  if (!thread) {
    return (
      <div className="flex flex-1 items-center justify-center">
        <Loader2 className="h-5 w-5 animate-spin text-faint" />
      </div>
    );
  }

  const repoUrl = `https://github.com/${thread.repo}/tree/${thread.commit_sha}`;
  const liveCtx: CitationContext = live ? { ...ctx, knownFiles: new Set(filesFrom(live.steps)) } : ctx;
  const needsKey = notice?.status === 403 || notice?.status === 429 || notice?.status === 503;
  const redownloading = notice?.status === 409;
  const [owner, name] = thread.repo.split('/');

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <header className="flex h-14 shrink-0 items-center justify-between gap-3 border-b border-line px-5 md:px-8">
        <div className="flex min-w-0 items-baseline gap-3">
          <a
            href={repoUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="group flex min-w-0 items-baseline gap-1 text-[14px] transition"
          >
            <span className="truncate text-muted group-hover:text-ink-soft">{owner}/</span>
            <span className="truncate font-medium text-ink">{name}</span>
            <ArrowUpRight className="h-3.5 w-3.5 shrink-0 self-center text-faint group-hover:text-accent" />
          </a>
          <span className="hidden sm:inline-flex items-center gap-1 rounded-md border border-line px-1.5 py-0.5 font-mono text-[10.5px] text-faint">
            <GitCommitHorizontal className="h-3 w-3" />
            {thread.commit_sha.slice(0, 7)}
          </span>
        </div>
        <button
          type="button"
          onClick={() => void newThread()}
          disabled={newThreadBusy || !!live}
          className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-line-strong px-3 py-1.5 text-[12.5px] text-ink-soft transition hover:border-accent/40 hover:text-ink disabled:opacity-40"
        >
          <Plus className="h-3.5 w-3.5" /> New thread
        </button>
      </header>

      <div className="flex-1 overflow-y-auto">
        <div className="mx-auto max-w-[740px] space-y-10 px-5 pb-10 pt-10 md:px-8">
          {thread.messages.length === 0 && !live && (
            <div className="rise pt-[6vh]">
              <p className="font-mono text-[11px] uppercase tracking-[0.22em] text-accent">New thread</p>
              <h2 className="mt-3 font-serif text-[36px] leading-tight text-ink">
                What would you like to know about <span className="italic">{name}</span>?
              </h2>
              <p className="mt-3 text-[14px] text-muted">
                Answers link to the exact lines at commit{' '}
                <span className="font-mono text-ink-soft">{thread.commit_sha.slice(0, 7)}</span>.
              </p>
              <div className="mt-8 grid gap-2">
                {SUGGESTIONS.map((suggestion) => (
                  <button
                    key={suggestion}
                    type="button"
                    onClick={() => void ask(suggestion)}
                    className="group flex items-center justify-between gap-4 rounded-xl border border-line bg-surface/70 px-4 py-3.5 text-left text-[14px] text-ink-soft transition hover:border-accent/35 hover:text-ink"
                  >
                    {suggestion}
                    <ArrowRight className="h-4 w-4 shrink-0 text-faint transition group-hover:translate-x-0.5 group-hover:text-accent" />
                  </button>
                ))}
              </div>
            </div>
          )}

          {thread.messages.map((message) =>
            message.role === 'user' ? (
              <Question key={message.id} text={message.content} />
            ) : (
              <article key={message.id} className="space-y-5" data-testid="assistant-message">
                {STATUS_BADGE[message.status] && (
                  <span
                    className={`inline-flex rounded-full border px-2.5 py-0.5 text-[11px] ${STATUS_BADGE[message.status].tone}`}
                  >
                    {STATUS_BADGE[message.status].text}
                  </span>
                )}
                {message.content ? (
                  <Answer
                    text={message.content}
                    citations={{ ...ctx, knownFiles: new Set(message.files_read ?? []) }}
                  />
                ) : (
                  <p className="text-[14px] italic text-faint">No answer was produced.</p>
                )}
                <div className={`space-y-4 ${(message.files_read ?? []).length > 0 ? 'border-t border-line pt-4' : ''}`}>
                  <Sources files={message.files_read ?? []} ctx={ctx} />
                  <StepsToggle steps={savedSteps(message)} ctx={ctx} meta={<MessageMeta message={message} />} />
                </div>
              </article>
            ),
          )}

          {live && (
            <>
              <Question text={live.question} />
              <div className="space-y-6" data-testid="live-answer">
                {live.steps.length > 0 && <ToolSteps steps={live.steps} ctx={ctx} />}
                {live.notes.map((note) => (
                  <p key={note} className="text-[12.5px] text-accent">{note}</p>
                ))}
                {live.text ? (
                  <Answer text={live.text} citations={liveCtx} streaming />
                ) : (
                  <p className="shimmer text-[14px]">{STAGE_LABEL[live.stage] ?? 'Working…'}</p>
                )}
              </div>
            </>
          )}

          {notice && (
            <div className="rise rounded-xl border border-danger/25 bg-danger/[0.06] p-4" role="alert">
              <div className="flex items-start gap-2.5">
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-danger" />
                <div className="space-y-2 text-[13.5px] leading-relaxed text-ink-soft">
                  <p>{notice.message}</p>
                  {needsKey && (
                    <button
                      type="button"
                      onClick={() => document.getElementById('openai-key-input')?.focus()}
                      className="inline-flex items-center gap-1 text-accent hover:text-accent-strong"
                    >
                      Add your OpenAI key <ArrowRight className="h-3.5 w-3.5" />
                    </button>
                  )}
                  {redownloading && (
                    <Link
                      href={`/repos/${thread.snapshot_id}`}
                      className="inline-flex items-center gap-1 text-accent hover:text-accent-strong"
                    >
                      Watch the download <ArrowRight className="h-3.5 w-3.5" />
                    </Link>
                  )}
                </div>
              </div>
            </div>
          )}
          <div ref={bottom} />
        </div>
      </div>

      <div className="relative shrink-0 px-5 pb-5 md:px-8">
        <div className="pointer-events-none absolute inset-x-0 -top-10 h-10 bg-gradient-to-t from-canvas to-transparent" />
        <form onSubmit={submit} className="mx-auto max-w-[676px]">
          <div className="flex items-end gap-2 rounded-2xl border border-line-strong bg-surface p-2 pl-4 shadow-[0_20px_60px_-25px_rgba(0,0,0,0.9)] transition focus-within:border-accent/45 focus-within:ring-4 focus-within:ring-accent/[0.07]">
            <textarea
              ref={composer}
              rows={1}
              aria-label="Your question"
              placeholder={`Ask about ${thread.repo}…`}
              value={input}
              onChange={(e) => {
                setInput(e.target.value);
                grow(e.target);
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  void ask(input);
                }
              }}
              disabled={!!live}
              className="max-h-48 min-h-[36px] flex-1 resize-none bg-transparent py-2 text-[15px] leading-relaxed text-ink placeholder-faint outline-none disabled:opacity-60"
            />
            {live ? (
              <button
                type="button"
                onClick={stop}
                className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-line-strong bg-raised text-ink transition hover:border-accent/45"
                aria-label="Stop"
                title="Stop"
              >
                <Square className="h-3 w-3 fill-current" />
              </button>
            ) : (
              <button
                type="submit"
                disabled={!input.trim()}
                className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-ink text-canvas transition hover:bg-white disabled:bg-raised disabled:text-faint"
                aria-label="Send"
              >
                <ArrowUp className="h-4 w-4" strokeWidth={2.25} />
              </button>
            )}
          </div>
          <p className="mt-2 text-center font-mono text-[10.5px] text-faint">
            Enter to send · Shift+Enter for a new line · answers cite commit {thread.commit_sha.slice(0, 7)}
          </p>
        </form>
      </div>
    </div>
  );
}
