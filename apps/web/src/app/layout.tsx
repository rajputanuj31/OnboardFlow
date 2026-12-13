import type { Metadata } from 'next';
import { Geist, Geist_Mono, Instrument_Serif } from 'next/font/google';
import AppShell from '@/components/AppShell';
import './globals.css';

const geistSans = Geist({ variable: '--font-geist-sans', subsets: ['latin'] });
const geistMono = Geist_Mono({ variable: '--font-geist-mono', subsets: ['latin'] });
const serif = Instrument_Serif({
  variable: '--font-instrument-serif',
  subsets: ['latin'],
  weight: '400',
  style: ['normal', 'italic'],
});

const description =
  'Ask questions about any GitHub repository. An agent searches the real code and answers with citations to exact files and lines.';

export const metadata: Metadata = {
  title: 'OnboardFlow: answers about any GitHub repo, cited to the line',
  description,
  authors: [{ name: 'Anuj Rajput', url: 'https://github.com/rajputanuj31' }],
  openGraph: {
    title: 'OnboardFlow',
    description,
    url: 'https://github.com/rajputanuj31/OnboardFlow',
    siteName: 'OnboardFlow',
    type: 'website',
  },
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" className={`${geistSans.variable} ${geistMono.variable} ${serif.variable} h-full antialiased`}>
      <body className="h-full">
        <AppShell>{children}</AppShell>
      </body>
    </html>
  );
}
