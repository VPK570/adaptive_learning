import Link from 'next/link';
import styles from './components/StatusPage.module.css';

export default function NotFound() {
  return (
    <div className={styles.wrap}>
      <h1 className={styles.title}>Page not found</h1>
      <p className={styles.text}>The page you were looking for does not exist or has moved.</p>
      <div className={styles.actions}>
        <Link className={styles.button} href="/">Home</Link>
      </div>
    </div>
  );
}
