// The visitor's own OpenAI key. Kept only in this browser (localStorage) and sent with each
// question in the X-OpenAI-Key header; the server uses it for that request and never stores it.
import { useSyncExternalStore } from 'react';

const STORAGE_KEY = 'onboardflow.openai_key';
const CHANGED = 'onboardflow:key-changed';
// Same rule as the API (routers/threads.py `_KEY_RE`), to catch typos before sending.
const KEY_RE = /^sk-[A-Za-z0-9_-]{20,300}$/;

export function getKey(): string {
  if (typeof window === 'undefined') return '';
  try {
    return window.localStorage.getItem(STORAGE_KEY) ?? '';
  } catch {
    return '';
  }
}

export function setKey(value: string): void {
  const key = value.trim();
  try {
    if (key) window.localStorage.setItem(STORAGE_KEY, key);
    else window.localStorage.removeItem(STORAGE_KEY);
  } catch {
    // storage disabled: the key simply isn't remembered
  }
  window.dispatchEvent(new Event(CHANGED));
}

export function looksLikeKey(value: string): boolean {
  return KEY_RE.test(value.trim());
}

function subscribe(onChange: () => void): () => void {
  window.addEventListener(CHANGED, onChange);
  window.addEventListener('storage', onChange);
  return () => {
    window.removeEventListener(CHANGED, onChange);
    window.removeEventListener('storage', onChange);
  };
}

export function useKey(): string {
  return useSyncExternalStore(subscribe, getKey, () => '');
}
