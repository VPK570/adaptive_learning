import type { Metadata, Viewport } from 'next';
import localFont from 'next/font/local';
import './globals.css';
import { Providers } from './providers';

/** Interface text. */
const atkinson = localFont({
  src: './fonts/atkinson-next-latin.woff2',
  weight: '200 800',
  variable: '--font-atkinson',
  display: 'swap',
});

/** Anything a student reads to learn: answers, questions, cards, exam papers. */
const literata = localFont({
  src: [
    { path: './fonts/literata-latin.woff2', weight: '200 900', style: 'normal' },
    { path: './fonts/literata-italic-latin.woff2', weight: '200 900', style: 'italic' },
  ],
  variable: '--font-literata',
  display: 'swap',
});

const mono = localFont({
  src: './fonts/atkinson-mono-latin.woff2',
  weight: '200 800',
  variable: '--font-atkinson-mono',
  display: 'swap',
  preload: false,
});

export const metadata: Metadata = {
  title: { default: 'Vbook LM', template: '%s | Vbook LM' },
  description: 'A tutor that has read your course notes.',
};

export const viewport: Viewport = {
  themeColor: '#17402f',
  viewportFit: 'cover',
};

// Runs before first paint, so a dark-theme user never sees a light flash. Keep in step with ThemeContext.
const themeScript = `(function(){try{var s=localStorage.getItem('theme');var d=s==='dark'||(s!=='light'&&matchMedia('(prefers-color-scheme: dark)').matches);document.documentElement.classList.toggle('dark',d)}catch(e){}})()`;

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning className={`${atkinson.variable} ${literata.variable} ${mono.variable}`}>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
      </head>
      <body><Providers>{children}</Providers></body>
    </html>
  );
}
