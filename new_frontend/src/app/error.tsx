'use client' // Error boundaries must be Client Components

import { useEffect } from 'react';
import StatusPage from './components/StatusPage';

export default function ErrorPage({ error, retry }: { error: unknown; retry: () => void }) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <div role="alert">
      <StatusPage
        title="Something went wrong"
        body="This page stopped working. Try again, or go back to the start page."
        onRetry={() => retry()}
      />
    </div>
  );
}
