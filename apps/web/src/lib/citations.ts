// Turns `path:line` / `path:start-end` citations in an answer into links to that exact commit
// on GitHub. Works on the markdown syntax tree, so code blocks are never rewritten, and builds
// every URL from validated parts (never from model text as-is).
import type { InlineCode, Link, Parent, PhrasingContent, Root, Text } from 'mdast';

export interface CitationContext {
  repo: string; // owner/name
  commitSha: string;
  knownFiles?: ReadonlySet<string>; // files the agent read; bare paths link only if known
}

const REPO_RE = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;
const SHA_RE = /^[0-9a-f]{40}$/;
// A path with a file extension, then :line or :start-end. Not preceded by a path/URL character.
const CITATION_RE =
  /(?<![\w/.:-])((?:\.\/)?(?:[\w.-]+\/)*[\w.-]*\w\.[A-Za-z0-9]{1,10}):(\d{1,7})(?:-(\d{1,7}))?(?![\w-])/g;
const PATH_RE = /^(?:\.\/)?(?:[\w.+@-]+\/)*[\w.+@-]+$/;

export function fileUrl(
  ctx: CitationContext,
  path: string,
  start?: number,
  end?: number,
): string | null {
  const clean = path.replace(/^\.\//, '');
  if (!REPO_RE.test(ctx.repo) || !SHA_RE.test(ctx.commitSha)) return null;
  if (!PATH_RE.test(clean) || clean.split('/').some((part) => part === '..' || part === '.'))
    return null;
  const encoded = clean.split('/').map(encodeURIComponent).join('/');
  let anchor = '';
  if (start !== undefined && start > 0) {
    anchor = `#L${start}`;
    if (end !== undefined && end > start) anchor += `-L${end}`;
  }
  return `https://github.com/${ctx.repo}/blob/${ctx.commitSha}/${encoded}${anchor}`;
}

/** Plausible as a citation: in a folder (has "/") or a file the agent actually read. */
function trusted(ctx: CitationContext, path: string): boolean {
  const clean = path.replace(/^\.\//, '');
  return clean.includes('/') || (ctx.knownFiles?.has(clean) ?? false);
}

function link(url: string, children: PhrasingContent[]): Link {
  return { type: 'link', url, title: null, children } as Link;
}

export function splitCitations(ctx: CitationContext, value: string): PhrasingContent[] {
  const out: PhrasingContent[] = [];
  let last = 0;
  for (const match of value.matchAll(CITATION_RE)) {
    const [whole, path, start, end] = match;
    const index = match.index ?? 0;
    if (!trusted(ctx, path)) continue;
    const url = fileUrl(ctx, path, Number(start), end ? Number(end) : undefined);
    if (!url) continue;
    if (index > last) out.push({ type: 'text', value: value.slice(last, index) } as Text);
    out.push(link(url, [{ type: 'text', value: whole } as Text]));
    last = index + whole.length;
  }
  if (last === 0) return [{ type: 'text', value } as Text];
  if (last < value.length) out.push({ type: 'text', value: value.slice(last) } as Text);
  return out;
}

function inlineCodeLink(ctx: CitationContext, node: InlineCode): Link | null {
  const value = node.value.trim();
  const cited = /^(.+?):(\d{1,7})(?:-(\d{1,7}))?$/.exec(value);
  if (cited && trusted(ctx, cited[1])) {
    const url = fileUrl(ctx, cited[1], Number(cited[2]), cited[3] ? Number(cited[3]) : undefined);
    return url ? link(url, [node]) : null;
  }
  const clean = value.replace(/^\.\//, '');
  if (ctx.knownFiles?.has(clean)) {
    const url = fileUrl(ctx, clean);
    return url ? link(url, [node]) : null;
  }
  return null;
}

function walk(ctx: CitationContext, parent: Parent): void {
  const next: Parent['children'] = [];
  for (const child of parent.children) {
    if (child.type === 'text') {
      next.push(...splitCitations(ctx, child.value));
    } else if (child.type === 'inlineCode') {
      next.push(inlineCodeLink(ctx, child) ?? child);
    } else {
      // Never inside existing links or code blocks.
      if (child.type !== 'link' && child.type !== 'linkReference' && 'children' in child) {
        walk(ctx, child as Parent);
      }
      next.push(child);
    }
  }
  parent.children = next as Parent['children'];
}

/** remark plugin: `remarkPlugins={[[remarkCitations, ctx]]}`. */
export function remarkCitations(ctx: CitationContext) {
  return (tree: Root) => walk(ctx, tree);
}
