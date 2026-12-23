'use client' // Error boundaries must be Client Components

import { useEffect } from 'react';

// Replaces the root layout when it (or a provider in it) throws, so it renders its own
// <html>/<body> and cannot rely on globals.css, fonts or providers being loaded.
export default function GlobalError({ error, retry }: { error: unknown; retry: () => void }) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <html lang="en">
      <body style={{ margin: 0, fontFamily: 'system-ui, sans-serif', background: '#17402f', color: '#f4f8f3' }}>
        <title>Something went wrong</title>
        <main role="alert" style={{ minHeight: '100vh', display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 16, padding: 24, textAlign: 'center' }}>
          <h1 style={{ margin: 0, fontSize: 24 }}>Something went wrong</h1>
          <p style={{ margin: 0, maxWidth: 420, lineHeight: 1.5 }}>
            The app hit an unexpected error. You can try again, or reload from the start.
          </p>
          <div style={{ display: 'flex', gap: 12 }}>
            <button onClick={() => retry()} style={{ padding: '10px 18px', borderRadius: 8, border: 'none', background: '#ffe45c', color: '#1c1d06', fontSize: 15, cursor: 'pointer' }}>
              Try again
            </button>
            {/* Plain anchor on purpose: a full reload rebuilds the root layout. */}
            {/* eslint-disable-next-line @next/next/no-html-link-for-pages */}
            <a href="/" style={{ padding: '10px 18px', borderRadius: 8, border: '1px solid #bcd3c6', color: 'inherit', fontSize: 15, textDecoration: 'none' }}>
              Home
            </a>
          </div>
        </main>
      </body>
    </html>
  );
}
