import Link from 'next/link';
import styles from './StatusPage.module.css';

export default function StatusPage({
  code,
  title,
  body,
  onRetry,
}: {
  code?: string;
  title: string;
  body: string;
  onRetry?: () => void;
}) {
  return (
    <main className={styles.wrap}>
      <div className={styles.card}>
        {code && <p className={styles.code}>{code}</p>}
        <h1 className={styles.title}>{title}</h1>
        <p className={styles.body}>{body}</p>
        <div className={styles.actions}>
          {onRetry && (
            <button type="button" className={styles.primary} onClick={onRetry}>Try again</button>
          )}
          <Link href="/" className={onRetry ? styles.secondary : styles.primary}>Go to home</Link>
        </div>
      </div>
    </main>
  );
}
