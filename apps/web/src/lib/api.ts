// Typed client for the OnboardFlow API. Types come from openapi.json (`make web-types`).
// Requests go to /api/*, which Next.js rewrites to the API (next.config.ts), so the owner
// cookie is first-party and answers stream through the same origin.
import type { components } from './api-types';
import { getKey } from './key';

type Schemas = components['schemas'];
export type Snapshot = Schemas['SnapshotOut'];
export type SnapshotStatus = Schemas['SnapshotStatus'];
export type Thread = Schemas['ThreadOut'];
export type ThreadDetail = Schemas['ThreadDetailOut'];
export type Message = Schemas['MessageOut'];
export type Demo = Schemas['DemoOut'];

export const API_PREFIX = '/api';
export const KEY_HEADER = 'X-OpenAI-Key';

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

/** The API's `detail` as a readable message (FastAPI sends a string or a list of errors). */
export async function errorFrom(response: Response): Promise<ApiError> {
  let message = `Request failed (${response.status}).`;
  try {
    const body: unknown = await response.json();
    const detail = (body as { detail?: unknown }).detail;
    if (typeof detail === 'string') message = detail;
    else if (Array.isArray(detail)) {
      message = detail
        .map((d) => (typeof d === 'object' && d && 'msg' in d ? String(d.msg) : String(d)))
        .join('; ');
    }
  } catch {
    // not JSON (e.g. the API is down and the proxy answered): keep the generic message
  }
  if (response.status >= 500 && message.startsWith('Request failed')) {
    message = 'The server is unavailable right now. Please try again shortly.';
  }
  return new ApiError(message, response.status);
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_PREFIX}${path}`, {
    ...init,
    headers: { 'Content-Type': 'application/json', ...init?.headers },
  });
  if (!response.ok) throw await errorFrom(response);
  return (await response.json()) as T;
}

export const api = {
  addRepo: (url: string) =>
    call<Snapshot>('/repos', { method: 'POST', body: JSON.stringify({ url }) }),
  snapshot: (id: string) => call<Snapshot>(`/snapshots/${encodeURIComponent(id)}`),
  retrySnapshot: (id: string) =>
    call<Snapshot>(`/snapshots/${encodeURIComponent(id)}/retry`, { method: 'POST' }),
  createThread: (snapshotId: string) =>
    call<Thread>('/threads', { method: 'POST', body: JSON.stringify({ snapshot_id: snapshotId }) }),
  threads: () => call<Thread[]>('/threads'),
  thread: (id: string) => call<ThreadDetail>(`/threads/${encodeURIComponent(id)}`),
  demo: () => call<Demo>('/demo'),
};

export function snapshotEventsUrl(id: string): string {
  return `${API_PREFIX}/snapshots/${encodeURIComponent(id)}/events`;
}

/** POST a question; the caller reads the SSE body. Sends the visitor's key if they set one. */
export function postQuestion(threadId: string, content: string, signal: AbortSignal) {
  const key = getKey();
  return fetch(`${API_PREFIX}/threads/${encodeURIComponent(threadId)}/messages`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'text/event-stream',
      ...(key ? { [KEY_HEADER]: key } : {}),
    },
    body: JSON.stringify({ content }),
    signal,
  });
}
