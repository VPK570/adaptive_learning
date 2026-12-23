import styles from './Analytics.module.css';

/** Questions per day as columns. Only the peak is labelled; the rest show on hover, and in the table. */
export default function DayChart({ days, label }: {
  days: { key: string; count: number }[];
  label: (key: string, withWeekday: boolean) => string;
}) {
  const max = Math.max(...days.map(d => d.count), 1);
  const peak = days.findIndex(d => d.count === max);
  const dense = days.length > 10;
  // On the long view, name every fifth day, counted back from today.
  const named = (i: number) => !dense || (days.length - 1 - i) % 5 === 0;

  return (
    <>
      <div className={`${styles.chart} ${dense ? styles.dense : ''}`} aria-hidden="true">
        {days.map((d, i) => (
          <div key={d.key} className={styles.day}>
            <div className={styles.plot}>
              <span className={`${styles.value} ${i === peak ? styles.peak : ''}`} style={{ bottom: `calc(${(d.count / max) * 100}% + 4px)` }}>
                {d.count}<span className={styles.valueDay}> on {label(d.key, false)}</span>
              </span>
              <span className={styles.column} style={{ height: `${(d.count / max) * 100}%` }} />
            </div>
            <span className={styles.dayName}>{named(i) ? label(d.key, false) : ''}</span>
          </div>
        ))}
      </div>
      <details className={styles.asTable}>
        <summary>See the numbers</summary>
        <table>
          <thead><tr><th scope="col">Day</th><th scope="col">Questions</th></tr></thead>
          <tbody>{days.map(d => <tr key={d.key}><td>{label(d.key, true)}</td><td>{d.count}</td></tr>)}</tbody>
        </table>
      </details>
    </>
  );
}
