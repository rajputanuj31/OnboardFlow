'use client';

import { useMemo, useState, type ComponentProps } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Check, Copy } from 'lucide-react';
import { remarkCitations, type CitationContext } from '@/lib/citations';

// Model output is untrusted: no raw HTML is rendered (no rehype-raw), react-markdown drops
// unsafe URL schemes such as javascript:, and links open in a new tab without a referrer.

function CodeBlock({ code, language }: { code: string; language: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // clipboard blocked: nothing to do
    }
  };
  return (
    <div className="group/code my-5 overflow-hidden rounded-xl border border-line bg-[#0e0e10]">
      <div className="flex items-center justify-between border-b border-line px-4 py-2">
        <span className="font-mono text-[10.5px] uppercase tracking-[0.14em] text-faint">
          {language || 'code'}
        </span>
        <button
          type="button"
          onClick={copy}
          className="flex items-center gap-1.5 text-[11px] text-faint transition hover:text-ink-soft"
        >
          {copied ? <Check className="h-3 w-3 text-ok" /> : <Copy className="h-3 w-3" />}
          {copied ? 'Copied' : 'Copy'}
        </button>
      </div>
      <pre className="overflow-x-auto px-4 py-3.5 font-mono text-[12.5px] leading-[1.7] text-ink-soft">
        <code>{code}</code>
      </pre>
    </div>
  );
}

function Code({ className, children }: ComponentProps<'code'>) {
  const text = String(children ?? '');
  const language = /language-([\w-]+)/.exec(className ?? '')?.[1] ?? '';
  if (language || text.includes('\n')) {
    return <CodeBlock code={text.replace(/\n$/, '')} language={language} />;
  }
  return <code>{children}</code>;
}

function ExternalLink({ href, children }: ComponentProps<'a'>) {
  return (
    <a href={href} target="_blank" rel="noopener noreferrer nofollow">
      {children}
    </a>
  );
}

export default function Answer({
  text,
  citations,
  streaming = false,
}: {
  text: string;
  citations: CitationContext;
  streaming?: boolean;
}) {
  const plugins = useMemo(
    () => [remarkGfm, [remarkCitations, citations] as const],
    [citations],
  );
  return (
    <div className={`answer${streaming ? ' caret' : ''}`} data-testid="answer">
      <ReactMarkdown
        // react-markdown's plugin list type is wider than what we pass
        remarkPlugins={plugins as never}
        components={{ code: Code, pre: ({ children }) => <>{children}</>, a: ExternalLink }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}
