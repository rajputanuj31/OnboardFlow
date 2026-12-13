// Events streamed by POST /threads/{id}/messages (see routers/threads.py and agent/loop.py).
// The integration test `SSE_REQUIRED` in apps/api pins the same fields.

export type ToolArgs = Record<string, unknown>;

export type AnswerEvent =
  | { type: 'status'; stage: string; turn?: number }
  | { type: 'tool_call'; id: string; name: string; args: ToolArgs; repeat?: boolean }
  | {
      type: 'tool_result';
      id: string;
      name: string;
      chars: number;
      truncated: boolean;
      error: boolean;
      paths: string[];
    }
  | { type: 'token'; text: string }
  | { type: 'answer_reset' }
  | { type: 'note'; text: string }
  | { type: 'error'; message: string }
  | {
      type: 'done';
      message_id: string;
      status: 'complete' | 'partial' | 'error' | 'cancelled';
      route: string | null;
      tool_calls: number;
      files_read: string[];
      usage: { input_tokens: number; output_tokens: number; cached_tokens: number };
      cost_usd: number;
      latency_ms: number;
    };

const TYPES = new Set([
  'status',
  'tool_call',
  'tool_result',
  'token',
  'answer_reset',
  'note',
  'error',
  'done',
]);

export function asAnswerEvent(value: unknown): AnswerEvent | null {
  if (typeof value !== 'object' || value === null) return null;
  const type = (value as { type?: unknown }).type;
  return typeof type === 'string' && TYPES.has(type) ? (value as AnswerEvent) : null;
}
