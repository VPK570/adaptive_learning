import type { StudentStats } from '@/lib/api/types';
import { utcDay, utcDays } from '@/lib/days';
import styles from './ActivityGrid.module.css';

type Activity = StudentStats['activity'];
const WEEKS = 12;
const LEVELS = [1, 5, 12, 25]; // things done in a day from which each darker shade starts

const name = (key: string, options: Intl.DateTimeFormatOptions) => new Date(key).toLocaleDateString(undefined, { ...options, timeZone: 'UTC' });
const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

function describe(key: string, day?: Activity[number]): string {
  const what = [
    day?.answered && plural(day.answered, 'answer'),
    day?.asked && `${plural(day.asked, 'question')} to the tutor`,
  ].filter(Boolean).join(', ');
  return `${name(key, { weekday: 'long', day: 'numeric', month: 'long' })}: ${what || 'nothing'}`;
}

/** Twelve weeks of studying, one square a day, a column a week. Days are UTC, like the streak. */
export default function ActivityGrid({ activity }: { activity: Activity }) {
  const byDay = new Map(activity.map(a => [a.day, a]));
  const today = new Date(`${utcDay()}T00:00:00Z`);
  const sinceMonday = (today.getUTCDay() + 6) % 7;
  const keys = utcDays((WEEKS - 1) * 7 + sinceMonday + 1);
  const weeks = Array.from({ length: WEEKS }, (_, w) => keys.slice(w * 7, w * 7 + 7));
  const studied = keys.filter(k => byDay.has(k)).length;

  return (
    <figure className={styles.figure}>
      <div className={styles.grid} role="img" aria-label={`Studied on ${plural(studied, 'day')} in the last ${WEEKS} weeks`}>
        {weeks.map((week, w) => {
          // Name a month above the first week that starts in it.
          const month = name(week[0], { month: 'short' });
          const named = w === 0 ? month !== name(weeks[1][0], { month: 'short' }) ? '' : month
            : month !== name(weeks[w - 1][0], { month: 'short' }) ? month : '';
          return (
            <div key={week[0]} className={styles.week}>
              <span className={styles.month}>{named}</span>
              {week.map(key => {
                const day = byDay.get(key);
                const n = (day?.asked ?? 0) + (day?.answered ?? 0);
                return <span key={key} className={styles.day} data-level={LEVELS.filter(l => n >= l).length} title={describe(key, day)} />;
              })}
            </div>
          );
        })}
      </div>
      <figcaption className={styles.caption}>
        <span>{plural(studied, 'day')} in {WEEKS} weeks</span>
        <span className={styles.scale} aria-hidden="true">
          Less{[0, 1, 2, 3, 4].map(l => <span key={l} className={styles.day} data-level={l} />)}More
        </span>
      </figcaption>
    </figure>
  );
}

const LETTERS = ['M', 'T', 'W', 'T', 'F', 'S', 'S'];

/** Monday to Sunday of this week, ticked on the days with any studying. */
export function WeekStrip({ activity }: { activity: Activity }) {
  const done = new Set(activity.map(a => a.day));
  const today = utcDay();
  const monday = new Date(`${today}T00:00:00Z`);
  monday.setUTCDate(monday.getUTCDate() - ((monday.getUTCDay() + 6) % 7));
  const days = LETTERS.map((letter, i) => {
    const d = new Date(monday);
    d.setUTCDate(d.getUTCDate() + i);
    const key = d.toISOString().slice(0, 10);
    return { key, letter, done: done.has(key), today: key === today, future: key > today };
  });
  const count = days.filter(d => d.done).length;
  return (
    <div className={styles.strip} role="img" aria-label={`Studied on ${plural(count, 'day')} this week`}>
      {days.map(d => (
        <span key={d.key} className={styles.stripDay} data-today={d.today || undefined} data-future={d.future || undefined}>
          {d.letter}
          <span className={styles.day} data-level={d.done ? 4 : 0} />
        </span>
      ))}
    </div>
  );
}
