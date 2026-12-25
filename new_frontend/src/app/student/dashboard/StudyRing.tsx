import React, { useId, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ButtonLink, Empty, Loading, Notice } from '@/app/components/ui';
import { analyticsApi } from '@/lib/api/analytics';
import { getErrorMessage } from '@/lib/errors';
import { markerFor, markerVar } from '@/lib/markers';
import { friendlyDate, plural } from '@/lib/study';
import { ringArcs, studyTimes } from '@/lib/studyTimes';
import styles from './StudyRing.module.css';

const R = 74;
const WIDTH = 24;
const point = (turn: number, r: number) => {
  const a = 2 * Math.PI * turn - Math.PI / 2;
  return `${(100 + r * Math.cos(a)).toFixed(2)} ${(100 + r * Math.sin(a)).toFixed(2)}`;
};
/** A slice of the ring from one fraction of a turn to another, with a gap of 2.5 on both ends together. */
function slice(from: number, to: number, whole: boolean) {
  const [outer, inner] = [R + WIDTH / 2, R - WIDTH / 2];
  if (whole) return [outer, inner].map(r => `M${point(0, r)}A${r} ${r} 0 1 1 ${point(0.5, r)}A${r} ${r} 0 1 1 ${point(0, r)}Z`).join('');
  const gap = (r: number) => 1.25 / (2 * Math.PI * r);
  const big = to - from > 0.5 ? 1 : 0;
  return `M${point(from + gap(outer), outer)}A${outer} ${outer} 0 ${big} 1 ${point(to - gap(outer), outer)}L${point(to - gap(inner), inner)}A${inner} ${inner} 0 ${big} 0 ${point(from + gap(inner), inner)}Z`;
}

/** How the chalk is laid on. Together with the number it tells the parts apart without their colour. */
const STROKES = [
  null, // laid on flat
  <path key="1" d="M-2 2L2 -2M0 8L8 0M6 10L10 6" strokeWidth="3" />,
  <path key="2" d="M2 2h0M6 6h0" strokeWidth="4" strokeLinecap="round" />,
  <path key="3" d="M0 2H8M0 6H8" strokeWidth="2" />,
  <path key="4" d="M-2 -2L10 10M-2 10L10 -2" strokeWidth="2" />,
  <path key="5" d="M2 0V8" strokeWidth="2" />,
];

/** Study time per subject since it is counted (#222): a ring drawn with chalk, and the same in a list with exact times. */
export default function StudyRing({ codes }: { codes: string[] }) {
  const { data, error, isFetching, refetch } = useQuery({
    queryKey: ['study-time', 'all'], queryFn: () => analyticsApi.getStudyTime(0), staleTime: 30_000,
  });
  const id = useId().replace(/[^\w-]/g, '');
  const [on, setOn] = useState<number | null>(null);
  const courses = data?.courses.filter(c => c.seconds > 0) ?? [];
  const { total, parts } = studyTimes(courses.map(c => c.seconds));
  const { arcs, stretched } = ringArcs(courses.map(c => c.seconds));
  const shown = arcs.filter(a => a.index !== null).length;
  // Among the subjects in the ring, so that no two parts share a colour. With few subjects it is the subject's own.
  const palette = courses.length > shown ? courses.slice(0, shown).map(c => c.course_code) : [...new Set([...codes, ...courses.map(c => c.course_code)])];
  const colour = (i: number | null) => (i === null || i >= shown ? 'var(--chalk-dim)' : markerVar(markerFor(courses[i].course_code, palette)));
  const arcOf = (i: number) => (i < shown ? i : shown);

  return (
    <section aria-labelledby="time-title" className={styles.time}>
      <h2 id="time-title">Study time</h2>
      {error && !data ? (
        <Notice onRetry={() => refetch()} retrying={isFetching}>{getErrorMessage(error, 'Couldn’t load your study time.')}</Notice>
      ) : !data ? (
        <Loading label="Loading study time" lines={3} />
      ) : !courses.length ? (
        <Empty action={<ButtonLink size="sm" href="/student/flashcards">Make flashcards</ButtonLink>}>
          Read your notes, ask the tutor, or do cards and quizzes, and the minutes add up here for each subject.
        </Empty>
      ) : (
        <>
          <div className={styles.slate}>
            <svg viewBox="0 0 200 200" aria-hidden="true" onPointerLeave={() => setOn(null)}>
              <defs>
                {arcs.map((a, n) => STROKES[a.index === null ? 5 : n % 6] && (
                  <pattern key={n} id={`${id}-${n}`} width="8" height="8" patternUnits="userSpaceOnUse">
                    <g style={{ stroke: colour(a.index) }}>{STROKES[a.index === null ? 5 : n % 6]}</g>
                  </pattern>
                ))}
              </defs>
              {arcs.map((a, n) => {
                const flat = !STROKES[a.index === null ? 5 : n % 6];
                const [x, y] = point((a.from + a.to) / 2, R + WIDTH / 2 + 8).split(' ');
                return (
                  <g key={n} className={on !== null && on !== n ? styles.dim : undefined} onPointerEnter={() => setOn(n)} onPointerDown={() => setOn(n)}>
                    <path d={slice(a.from, a.to, arcs.length === 1)} fillRule="evenodd"
                      style={{ '--chalk-colour': colour(a.index), fill: flat ? colour(a.index) : `url(#${id}-${n})` } as React.CSSProperties} className={styles.part} />
                    {arcs.length > 1 && <text x={x} y={y}>{a.index === null ? `${shown + 1}+` : n + 1}</text>}
                  </g>
                );
              })}
            </svg>
            <p className={styles.middle} aria-hidden="true">
              {on === null || !arcs[on] ? <><strong>{total}</strong>in all</>
                : arcs[on].index === null ? <><strong>{plural(courses.length - shown, 'subject')}</strong>the rest</>
                : <><strong>{parts[on]}</strong><span>{courses[on].course_name}</span></>}
            </p>
          </div>
          <div className={styles.list}>
            <ol>
              {courses.map((c, i) => (
                <li key={c.course_code} className={on === arcOf(i) ? styles.on : undefined} onPointerEnter={() => setOn(arcOf(i))} onPointerLeave={() => setOn(null)}>
                  <span className={styles.number} aria-hidden="true">{i + 1}</span>
                  <span className={styles.name}>{c.course_name}</span>
                  <span className={styles.exact}>{parts[i]}</span>
                </li>
              ))}
            </ol>
            <p className={styles.sum}><span>Total</span><span>{total}</span></p>
            <p className={styles.hint}>
              Counted since {friendlyDate(data.since).replace(/^(Today|Yesterday)$/, d => d.toLowerCase())}. Time before that wasn’t recorded.
              {stretched && ' Very small parts are drawn a little wider, so that you can see them.'}
            </p>
          </div>
        </>
      )}
    </section>
  );
}
