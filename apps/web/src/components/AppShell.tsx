'use client';

import { useState, type ReactNode } from 'react';
import { Menu } from 'lucide-react';
import Sidebar from './Sidebar';

export default function AppShell({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="flex h-dvh overflow-hidden canvas-glow text-ink">
      {open && (
        <div
          className="fixed inset-0 bg-black/70 z-40 md:hidden backdrop-blur-sm"
          onClick={() => setOpen(false)}
        />
      )}
      <div
        className={`fixed inset-y-0 left-0 w-[264px] z-50 md:relative md:translate-x-0 transform transition-transform duration-300 shrink-0 h-full ${
          open ? 'translate-x-0' : '-translate-x-full'
        }`}
      >
        <Sidebar onNavigate={() => setOpen(false)} />
      </div>
      <main className="flex-1 flex flex-col h-full overflow-hidden min-w-0">
        <header className="flex md:hidden h-12 border-b border-line px-3 items-center shrink-0">
          <button
            onClick={() => setOpen(true)}
            className="p-2 text-muted hover:text-ink rounded-md"
            aria-label="Open menu"
          >
            <Menu className="w-5 h-5" />
          </button>
          <span className="ml-2 font-serif text-lg text-ink">OnboardFlow</span>
        </header>
        {children}
      </main>
    </div>
  );
}
