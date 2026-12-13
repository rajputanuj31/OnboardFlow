'use client';

import { useEffect, useState, type FormEvent } from 'react';
import { useRouter } from 'next/navigation';
import { AlertCircle, ArrowRight, ArrowUpRight, Loader2 } from 'lucide-react';
import { api, type Demo } from '@/lib/api';
import { useKey } from '@/lib/key';

const GITHUB_URL = /^https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/?$/;
const REPORT_URL = 'https://github.com/rajputanuj31/OnboardFlow/blob/v3/evals/reports/step04.md';

/** Accepts `owner/name`, `github.com/owner/name` or a full URL. */
function normalize(input: string): string {
  let value = input.trim().replace(/\.git$/, '').replace(/\/$/, '');
  if (/^[\w.-]+\/[\w.-]+$/.test(value)) value = `https://github.com/${value}`;
  else if (value.startsWith('github.com/')) value = `https://${value}`;
  else if (value.startsWith('http://github.com/')) value = value.replace('http://', 'https://');
  return value;
}

const STEPS = [
  { n: '01', title: 'Index', text: 'A shallow clone of one commit. Every file catalogued, nothing summarised away.' },
  { n: '02', title: 'Search', text: 'An agent greps, lists and opens files like an engineer would, within a fixed budget.' },
  { n: '03', title: 'Cite', text: 'Every claim links to the exact lines it came from. No evidence, no answer.' },
];

// From the step 4 evaluation (evals/reports/step04.md): 249 questions, LLM judge, 95% CIs.
const PROOF = [
  { value: '91.9', label: 'answer score on repos the model has never seen', note: 'out of 100' },
  { value: '+57', label: 'points over OnboardFlow v2 on the same questions', note: '95% CI 53–61' },
  { value: '0%', label: 'made-up answers when the code has no answer', note: '38 trick questions' },
];

export default function AddRepo() {
  const router = useRouter();
  const key = useKey();
  const [url, setUrl] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [demo, setDemo] = useState<Demo | null>(null);

  useEffect(() => {
    api.demo().then(setDemo, () => setDemo(null));
  }, []);

  const add = async (repoUrl: string) => {
    setError(null);
    const cleaned = normalize(repoUrl);
    if (!GITHUB_URL.test(cleaned)) {
      setError('Enter a public GitHub repository, like github.com/psf/requests');
      return;
    }
    setBusy(true);
    try {
      const snapshot = await api.addRepo(cleaned);
      router.push(`/repos/${snapshot.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not add that repository.');
      setBusy(false);
    }
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    void add(url);
  };

  const target = normalize(url).toLowerCase();
  const isDemo = !!demo?.repo && target === `https://github.com/${demo.repo}`.toLowerCase();
  const needsKey = !key && GITHUB_URL.test(normalize(url)) && !isDemo;

  return (
    <div className="flex-1 overflow-y-auto relative">
      <div className="dot-grid pointer-events-none absolute inset-x-0 top-0 h-[520px]" />
      <div className="relative mx-auto max-w-[760px] px-6 pt-[11vh] pb-20">
        <p className="rise font-mono text-[11px] uppercase tracking-[0.22em] text-accent">
          Repository Q&amp;A, grounded in source
        </p>
        <h1 className="rise mt-5 font-serif text-[44px] md:text-[64px] leading-[1.02] tracking-[-0.015em] text-ink">
          Ask any codebase.
          <br />
          <span className="italic text-ink-soft">Get answers cited to the line.</span>
        </h1>
        <p className="rise mt-6 max-w-[560px] text-[15.5px] leading-relaxed text-muted">
          Paste a public GitHub repository. An agent reads the actual code and links every claim to
          the exact lines at that commit. When the code doesn&apos;t say, it tells you so.
        </p>

        <form onSubmit={submit} className="rise mt-10">
          <div className="flex items-center gap-2 rounded-2xl border border-line-strong bg-surface/90 p-1.5 pl-5 shadow-[0_30px_80px_-30px_rgba(0,0,0,0.9)] transition focus-within:border-accent/45 focus-within:ring-4 focus-within:ring-accent/[0.07]">
            <span className="hidden sm:block font-mono text-[13px] text-faint select-none">github.com/</span>
            <label htmlFor="repo-url" className="sr-only">
              Repository URL
            </label>
            <input
              id="repo-url"
              type="text"
              inputMode="url"
              autoComplete="off"
              spellCheck={false}
              required
              placeholder="owner/repository"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              className="min-w-0 flex-1 bg-transparent py-2.5 text-[15px] text-ink placeholder-faint outline-none"
            />
            <button
              type="submit"
              disabled={busy}
              className="flex shrink-0 items-center gap-2 rounded-xl bg-ink px-4 py-2.5 text-[13.5px] font-medium text-canvas transition hover:bg-white disabled:opacity-60"
            >
              {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : null}
              {busy ? 'Adding' : 'Index repository'}
              {!busy && <ArrowRight className="h-4 w-4" />}
            </button>
          </div>

          <div className="mt-4 min-h-[24px] text-[13px]">
            {error ? (
              <p className="flex items-start gap-2 text-danger" role="alert">
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                {error}
              </p>
            ) : needsKey ? (
              <p className="text-muted">
                Asking about this repository needs your own OpenAI key (bottom left).
                {demo?.repo ? ` The demo, ${demo.repo}, works without one.` : ''}
              </p>
            ) : demo?.repo ? (
              <p className="flex flex-wrap items-center gap-x-3 gap-y-2 text-muted">
                No key?
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void add(`https://github.com/${demo.repo}`)}
                  className="group inline-flex items-center gap-1.5 rounded-full border border-line-strong bg-raised/70 px-3 py-1 font-mono text-[12px] text-ink-soft transition hover:border-accent/45 hover:text-ink disabled:opacity-60"
                >
                  {demo.repo}
                  <ArrowRight className="h-3 w-3 text-accent transition group-hover:translate-x-0.5" />
                </button>
                <span className="text-faint">
                  {demo.available
                    ? 'free demo, no key needed'
                    : key
                      ? 'demo limit reached today; your key will be used'
                      : 'demo limit reached today; add your key to continue'}
                </span>
              </p>
            ) : null}
          </div>
        </form>

        <section className="mt-20 grid gap-8 border-t border-line pt-10 sm:grid-cols-3">
          {STEPS.map((step) => (
            <div key={step.n}>
              <div className="font-mono text-[11px] text-accent">{step.n}</div>
              <h3 className="mt-2 font-serif text-[22px] text-ink">{step.title}</h3>
              <p className="mt-1.5 text-[13.5px] leading-relaxed text-muted">{step.text}</p>
            </div>
          ))}
        </section>

        <section className="mt-14 rounded-2xl border border-line bg-surface/60 p-6 md:p-8">
          <div className="flex items-baseline justify-between gap-4">
            <h2 className="text-[12px] font-medium uppercase tracking-[0.16em] text-faint">Measured, not claimed</h2>
            <a
              href={REPORT_URL}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 text-[12.5px] text-muted transition hover:text-accent"
            >
              Full report <ArrowUpRight className="h-3.5 w-3.5" />
            </a>
          </div>
          <div className="mt-6 grid gap-8 sm:grid-cols-3">
            {PROOF.map((item) => (
              <div key={item.value}>
                <div className="font-serif text-[46px] leading-none text-ink">{item.value}</div>
                <p className="mt-3 text-[13px] leading-snug text-ink-soft">{item.label}</p>
                <p className="mt-1 font-mono text-[11px] text-faint">{item.note}</p>
              </div>
            ))}
          </div>
          <p className="mt-7 border-t border-line pt-4 text-[12px] leading-relaxed text-faint">
            249 questions over five repositories, graded by an LLM judge against reference answers.
            v2 used a smaller model; the report includes a same-model baseline and every caveat.
          </p>
        </section>
      </div>
    </div>
  );
}
