// Tells the sidebar to reload the thread list (after a thread is created or answered).
const CHANGED = 'onboardflow:threads-changed';

export function threadsChanged(): void {
  window.dispatchEvent(new Event(CHANGED));
}

export function onThreadsChanged(listener: () => void): () => void {
  window.addEventListener(CHANGED, listener);
  return () => window.removeEventListener(CHANGED, listener);
}
