'use client';

import { useState } from 'react';
import { Eye, EyeOff, X } from 'lucide-react';
import { looksLikeKey, setKey, useKey } from '@/lib/key';

export default function KeySettings() {
  const saved = useKey();
  const [draft, setDraft] = useState<string | null>(null);
  const [show, setShow] = useState(false);
  const value = draft ?? saved;
  const invalid = value.trim() !== '' && !looksLikeKey(value);

  const update = (next: string) => {
    setDraft(next);
    if (next.trim() === '' || looksLikeKey(next)) setKey(next);
  };

  return (
    <div className="m-3 rounded-xl border border-line bg-raised/50 p-3.5" id="openai-key">
      <div className="flex items-center justify-between">
        <label htmlFor="openai-key-input" className="text-[12px] font-medium text-ink-soft">
          OpenAI key
        </label>
        <span className="flex items-center gap-1.5 text-[10.5px] text-faint">
          <span className={`w-1.5 h-1.5 rounded-full ${saved ? 'bg-ok' : 'bg-faint'}`} />
          {saved ? 'Using your key' : 'Demo only'}
        </span>
      </div>
      <div className="relative mt-2.5 flex items-center">
        <input
          id="openai-key-input"
          type={show ? 'text' : 'password'}
          placeholder="sk-…"
          autoComplete="off"
          spellCheck={false}
          value={value}
          onChange={(e) => update(e.target.value)}
          className="w-full bg-canvas/70 border border-line focus:border-accent/50 focus:ring-2 focus:ring-accent/10 outline-none text-[12px] pl-2.5 pr-14 py-1.5 rounded-md text-ink-soft placeholder-faint font-mono transition-colors"
        />
        {value && (
          <button
            type="button"
            onClick={() => update('')}
            className="absolute right-7 text-faint hover:text-ink-soft p-1"
            aria-label="Remove key"
          >
            <X className="w-3 h-3" />
          </button>
        )}
        <button
          type="button"
          onClick={() => setShow(!show)}
          className="absolute right-1.5 text-faint hover:text-ink-soft p-1"
          aria-label={show ? 'Hide key' : 'Show key'}
        >
          {show ? <EyeOff className="w-3 h-3" /> : <Eye className="w-3 h-3" />}
        </button>
      </div>
      <p className={`mt-2 text-[11px] leading-snug ${invalid ? 'text-danger' : 'text-faint'}`}>
        {invalid
          ? 'That does not look like an OpenAI key (they start with sk-).'
          : saved
            ? 'Stays in this browser, sent only with your questions. Never stored on the server.'
            : 'Optional. Add one to ask about any repository; it never leaves this browser except with your questions.'}
      </p>
    </div>
  );
}
