import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import Answer from './Answer';

const ctx = { repo: 'psf/requests', commitSha: 'b'.repeat(40), knownFiles: new Set(['setup.py']) };
const render = (text: string) => renderToStaticMarkup(<Answer text={text} citations={ctx} />);

describe('Answer (untrusted model output)', () => {
  it('never renders raw HTML', () => {
    const html = render('hi <img src=x onerror="alert(1)"> <script>alert(2)</script> <iframe src="//evil"></iframe>');
    expect(html).not.toMatch(/<img|<script|<iframe/i); // no real elements
    expect(html).toContain('&lt;img'); // shown as text instead
  });

  it('drops javascript: and data: links', () => {
    const html = render('[a](javascript:alert(1)) [b](data:text/html,<b>x</b>) [c](https://example.com)');
    expect(html).not.toMatch(/javascript:|data:text/i);
    expect(html).toContain('href="https://example.com"');
    expect(html).toContain('rel="noopener noreferrer nofollow"');
  });

  it('links citations in text and inline code, but not inside code blocks', () => {
    const html = render(
      'See `src/requests/api.py:10-12` and setup.py:3.\n\n```python\n# src/requests/api.py:99\n```',
    );
    const sha = 'b'.repeat(40);
    expect(html).toContain(`https://github.com/psf/requests/blob/${sha}/src/requests/api.py#L10-L12`);
    expect(html).toContain(`https://github.com/psf/requests/blob/${sha}/setup.py#L3`);
    expect(html).not.toContain('api.py#L99');
  });
});
