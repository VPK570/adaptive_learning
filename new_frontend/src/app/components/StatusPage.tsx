import Link from 'next/link';
import Logo from './Logo';
import styles from './StatusPage.module.css';

/** A whole-page message: not found, error, no access. */
export default function StatusPage({ title, body, onRetry, linkLabel = 'Go to the start page' }: {
  title: string;
  body: string;
  onRetry?: () => void;
  linkLabel?: string;
}) {
  return (
    <main className={styles.board}>
      <div className={styles.inner}>
        <Logo size={44} />
        <h1 className={styles.title}>{title}</h1>
        <p className={styles.body}>{body}</p>
        <div className={styles.actions}>
          {onRetry && <button type="button" onClick={onRetry}>Try again</button>}
          <Link href="/">{linkLabel}</Link>
        </div>
      </div>
    </main>
  );
}

export function BoardLoading({ children = 'Loading…' }: { children?: React.ReactNode }) {
  return <div className={styles.board} role="status"><p className={styles.quiet}>{children}</p></div>;
}
