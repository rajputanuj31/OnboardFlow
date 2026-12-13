// Minimal Server-Sent Events reader for a fetch() body (EventSource cannot POST).
// Yields each event's parsed `data` JSON; skips comments (heartbeats) and malformed events.

export async function* readSse(
  body: ReadableStream<Uint8Array>,
): AsyncGenerator<unknown, void, undefined> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true }).replace(/\r\n?/g, '\n');
      let end: number;
      while ((end = buffer.indexOf('\n\n')) !== -1) {
        const parsed = parseEvent(buffer.slice(0, end));
        buffer = buffer.slice(end + 2);
        if (parsed !== undefined) yield parsed;
      }
    }
    const last = parseEvent(buffer + decoder.decode());
    if (last !== undefined) yield last;
  } finally {
    reader.releaseLock();
  }
}

export function parseEvent(block: string): unknown {
  const data = block
    .split('\n')
    .filter((line) => line.startsWith('data:'))
    .map((line) => line.slice(5).replace(/^ /, ''))
    .join('\n');
  if (!data) return undefined;
  try {
    return JSON.parse(data);
  } catch {
    return undefined;
  }
}
