'use client';

import { AlertTriangle, FileText, FolderTree, Search } from 'lucide-react';
import type { ToolArgs } from '@/lib/events';
import { fileUrl, type CitationContext } from '@/lib/citations';

export interface Step {
  id: string;
  name: string;
  args: ToolArgs;
  repeat?: boolean;
  done: boolean;
  error?: boolean;
  truncated?: boolean;
  paths?: string[];
}

const str = (value: unknown) => (typeof value === 'string' ? value : '');
const num = (value: unknown) => (typeof value === 'number' ? value : undefined);

function Label({ step, ctx }: { step: Step; ctx: CitationContext }) {
  if (step.name === 'read_file') {
    const path = str(step.args.path);
    const start = num(step.args.start_line);
    const end = num(step.args.end_line);
    const url = fileUrl(ctx, path, start, end);
    const lines = start ? `:${start}${end ? `–${end}` : ''}` : '';
    return (
      <>
        <span className="text-faint">Read </span>
        {url ? (
          <a href={url} target="_blank" rel="noopener noreferrer" className="text-ink-soft hover:text-accent transition-colors">
            {path}
            <span className="text-faint">{lines}</span>
          </a>
        ) : (
          <span className="text-ink-soft">{path}</span>
        )}
      </>
    );
  }
  if (step.name === 'grep') {
    const where = str(step.args.path_glob);
    return (
      <>
        <span className="text-faint">Searched </span>
        <span className="text-ink-soft">{str(step.args.pattern)}</span>
        {where && <span className="text-faint"> in {where}</span>}
      </>
    );
  }
  if (step.name === 'glob') {
    return (
      <>
        <span className="text-faint">Listed </span>
        <span className="text-ink-soft">{str(step.args.pattern)}</span>
      </>
    );
  }
  return <span className="text-ink-soft">{step.name}</span>;
}

function Icon({ name }: { name: string }) {
  const cls = 'h-3 w-3';
  if (name === 'read_file') return <FileText className={cls} />;
  if (name === 'glob') return <FolderTree className={cls} />;
  return <Search className={cls} />;
}

export default function ToolSteps({ steps, ctx }: { steps: Step[]; ctx: CitationContext }) {
  if (steps.length === 0) return null;
  return (
    <ol className="relative space-y-2 font-mono text-[11.5px]" data-testid="tool-steps">
      <span className="absolute left-[7.5px] top-2 bottom-2 w-px bg-line" aria-hidden />
      {steps.map((step) => (
        <li key={step.id} className="rise relative flex min-w-0 items-center gap-3">
          <span
            className={`relative z-10 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border bg-canvas ${
              step.done ? 'border-line-strong text-muted' : 'border-accent text-accent'
            }`}
          >
            {step.done ? <Icon name={step.name} /> : <span className="h-1 w-1 rounded-full bg-accent animate-pulse" />}
          </span>
          <span className="min-w-0 truncate">
            <Label step={step} ctx={ctx} />
          </span>
          <span className="ml-auto flex shrink-0 items-center gap-2 text-faint">
            {step.repeat && <span>repeat</span>}
            {step.done && !step.repeat && !step.error && step.name === 'grep' && step.paths && (
              <span>
                {step.paths.length === 0
                  ? 'no matches'
                  : `${step.paths.length}${step.paths.length >= 10 ? '+' : ''} files`}
              </span>
            )}
            {step.truncated && <span>truncated</span>}
            {step.error && (
              <span className="flex items-center gap-1 text-danger">
                <AlertTriangle className="h-3 w-3" /> failed
              </span>
            )}
          </span>
        </li>
      ))}
    </ol>
  );
}
