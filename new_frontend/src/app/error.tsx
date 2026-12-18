'use client' // Error boundaries must be Client Components

import { useEffect } from 'react';
import Link from 'next/link';
import styles from './components/StatusPage.module.css';

export default function ErrorPage({ error, retry }: { error: unknown; retry: () => void }) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <div className={styles.wrap} role="alert">
      <h1 className={styles.title}>Something went wrong</h1>
      <p className={styles.text}>This page hit an unexpected error. You can try again, or go back to the start.</p>
      <div className={styles.actions}>
        <button className={styles.button} onClick={() => retry()}>Try again</button>
        <Link className={`${styles.button} ${styles.secondary}`} href="/">Home</Link>
      </div>
    </div>
  );
}
