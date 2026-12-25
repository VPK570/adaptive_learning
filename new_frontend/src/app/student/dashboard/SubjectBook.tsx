import React from 'react';
import Link from 'next/link';
import { CourseIcon } from '@/app/components/CourseIcon';
import { Mark } from '@/app/components/ui';
import type { SubjectGoal } from '@/lib/api/types';
import { markerVar, type MarkerColour } from '@/lib/markers';
import { courseHref, moduleName, roadmapHref } from '@/lib/queries';
import styles from './SubjectBook.module.css';

function next(goal: NonNullable<SubjectGoal['goal']>) {
  if (goal.state === 'test') return 'All units done. The module test is next.';
  if (goal.state === 'waiting') return 'All units done. The test isn’t published yet.';
  if (goal.state === 'done') return goal.modules === 1 ? 'Module finished' : `All ${goal.modules} modules finished`;
  return `Next: ${goal.next_unit}`;
}

/**
 * A subject as an exercise book (#221): its cover opens the roadmap, and the ruler along the bottom says how
 * far the current module is. A course without a roadmap has no ruler and opens as a course.
 */
export default function SubjectBook({ course, goal, known, colour }: {
  course: { course_code: string; course_name: string; icon?: string | null; owner_name?: string | null };
  goal: SubjectGoal['goal'];
  /** 0-1, or null when it couldn't be loaded. */
  known: number | null;
  colour: MarkerColour;
}) {
  // Reading alone doesn't show that something is known, but it has been started then.
  const begun = !!goal && (goal.percent > 0 || goal.modules_done > 0);
  return (
    <div className={styles.book} style={{ '--cover': markerVar(colour) } as React.CSSProperties}>
      <Link href={goal ? roadmapHref(course.course_code) : courseHref(course.course_code)} className={styles.cover}>
        <span className={styles.label}>
          <span className={styles.name}>
            <CourseIcon icon={course.icon} className={styles.icon} />
            <Mark key={known === null ? 'wait' : 'known'} value={known ?? 0} colour={colour}>{course.course_name}</Mark>
          </span>
          <span className={styles.line}>{course.owner_name ? `Taught by ${course.owner_name}` : 'No faculty yet'}</span>
          <span className={styles.line}>{known === null ? ' ' : known > 0 ? `${Math.round(known * 100)}% known` : begun ? '0% known so far' : 'Not started'}</span>
        </span>
        {goal ? (
          <span className={styles.goal}>
            <span className={styles.module}><strong>{goal.percent}%</strong> of {moduleName(goal)}</span>
            <span className={styles.ruler} aria-hidden="true"><span style={{ width: `${goal.percent}%` }} /></span>
            <span className={styles.next}>{next(goal)}</span>
          </span>
        ) : (
          <span className={styles.goal}><span className={styles.next}>No roadmap yet. Opens your notes and the tutor.</span></span>
        )}
      </Link>
      {goal && <Link href={courseHref(course.course_code)} className={styles.tutor}>Notes and tutor<span className="sr-only"> for {course.course_name}</span></Link>}
    </div>
  );
}
