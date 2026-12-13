import { describe, expect, it } from 'vitest';
import { readSse } from './sse';

function stream(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
}

async function collect(chunks: string[]): Promise<unknown[]> {
  const out: unknown[] = [];
  for await (const event of readSse(stream(chunks))) out.push(event);
  return out;
}

describe('readSse', () => {
  it('parses events split across chunks and skips heartbeats', async () => {
    const events = await collect([
      'event: token\ndata: {"type":"tok',
      'en","text":"a"}\n\n: heartbeat\n\n',
      'event: done\r\ndata: {"type":"done"}\r\n\r\n',
    ]);
    expect(events).toEqual([{ type: 'token', text: 'a' }, { type: 'done' }]);
  });

  it('ignores malformed data and keeps going', async () => {
    expect(await collect(['data: {oops\n\ndata: {"type":"note","text":"x"}\n\n'])).toEqual([
      { type: 'note', text: 'x' },
    ]);
  });

  it('reads a final event without the trailing blank line', async () => {
    expect(await collect(['data: {"type":"done"}'])).toEqual([{ type: 'done' }]);
  });
});
