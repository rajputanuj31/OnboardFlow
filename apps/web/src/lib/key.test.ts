import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { looksLikeKey } from './key';

describe('looksLikeKey', () => {
  it('accepts OpenAI-style keys and rejects anything else', () => {
    expect(looksLikeKey(`sk-proj-${'A1_b'.repeat(10)}`)).toBe(true);
    expect(looksLikeKey('  sk-abcdefghijklmnopqrstuvwx  ')).toBe(true);
    expect(looksLikeKey('sk-short')).toBe(false);
    expect(looksLikeKey('hello')).toBe(false);
    expect(looksLikeKey(`sk-${'a'.repeat(30)} with space`)).toBe(false);
  });

  it('uses the same rule as the API', () => {
    const api = readFileSync(new URL('../../../api/src/onboardflow/routers/threads.py', import.meta.url), 'utf8');
    expect(api).toContain('re.compile(r"sk-[A-Za-z0-9_\\-]{20,300}")');
  });
});
