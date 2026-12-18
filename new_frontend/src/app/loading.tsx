import styles from './components/StatusPage.module.css';

export default function Loading() {
  return (
    <div className={styles.wrap} aria-busy="true">
      <p className={styles.text}>Loading…</p>
    </div>
  );
}
