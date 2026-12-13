import { describe, expect, it } from 'vitest';
import type { Link, Text } from 'mdast';
import { fileUrl, splitCitations, type CitationContext } from './citations';

const SHA = 'a'.repeat(40);
const ctx: CitationContext = { repo: 'psf/requests', commitSha: SHA, knownFiles: new Set(['setup.py']) };
const blob = `https://github.com/psf/requests/blob/${SHA}`;

function links(text: string): string[] {
  return splitCitations(ctx, text)
    .filter((n): n is Link => n.type === 'link')
    .map((n) => n.url);
}

describe('citations', () => {
  it('links path:line and path:start-end to the exact commit', () => {
    expect(links('see src/requests/sessions.py:120 and src/requests/models.py:10-24.')).toEqual([
      `${blob}/src/requests/sessions.py#L120`,
      `${blob}/src/requests/models.py#L10-L24`,
    ]);
  });

  it('keeps the surrounding text intact', () => {
    const nodes = splitCitations(ctx, '(pkg/core.py:2) done');
    expect(nodes.map((n) => (n.type === 'text' ? (n as Text).value : '[link]')).join('')).toBe(
      '([link]) done',
    );
  });

  it('links a top-level file only if the agent read it', () => {
    expect(links('setup.py:5 and example.com:8000 and README.md:3')).toEqual([`${blob}/setup.py#L5`]);
  });

  it('ignores URLs and times', () => {
    expect(links('http://localhost:8000/x.py:3 at 10:30')).toEqual([]);
  });

  it('never builds a URL from unsafe parts', () => {
    expect(fileUrl(ctx, '../secrets/x.py', 1)).toBeNull();
    expect(fileUrl(ctx, 'a/b"onmouseover=x.py', 1)).toBeNull();
    expect(fileUrl({ ...ctx, repo: 'javascript:alert(1)//x' }, 'a.py')).toBeNull();
    expect(fileUrl({ ...ctx, commitSha: 'main' }, 'a.py')).toBeNull();
    expect(fileUrl(ctx, 'dir with space/a.py')).toBeNull();
  });

  it('encodes path segments', () => {
    expect(fileUrl(ctx, './docs/a+b.md', 3, 3)).toBe(`${blob}/docs/a%2Bb.md#L3`);
  });
});
