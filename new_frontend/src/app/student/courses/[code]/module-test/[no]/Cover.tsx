import React from 'react';
import { Button } from '@/app/components/ui';
import type { StudentTest, TestQuestionType } from '@/lib/api/types';
import { moduleName } from '@/lib/queries';
import { useAuthStore } from '@/lib/store/authStore';
import styles from './Cover.module.css';

const KINDS: [TestQuestionType, string, string][] = [
  ['mcq', 'multiple-choice question', 'multiple-choice questions'],
  ['short_answer', 'short answer', 'short answers'],
  ['long_answer', 'long answer', 'long answers'],
];

/** The front of the answer booklet. */
export default function Cover({ courseCode, test, busy, onStart }: { courseCode: string; test: StudentTest; busy: boolean; onStart: () => void }) {
  const name = useAuthStore(s => s.user?.name);
  const kinds = KINDS.flatMap(([kind, one, many]) => {
    const n = test.kinds?.[kind];
    return n ? [`${n} ${n === 1 ? one : many}`] : [];
  });
  return (
    <div className={styles.cover}>
      <h1>Module test</h1>
      <dl className={styles.fields}>
        <div><dt>Name</dt><dd className={styles.written}>{name}</dd></div>
        <div><dt>Course</dt><dd>{courseCode}</dd></div>
        <div className={styles.wide}><dt>Module</dt><dd>{moduleName(test)}</dd></div>
      </dl>
      <p className={styles.worth}><strong>{test.marks} marks</strong> for {kinds.length > 1 ? `${kinds.slice(0, -1).join(', ')} and ${kinds.at(-1)}` : kinds[0]}.</p>
      <h2>Before you start</h2>
      <ul>
        <li>Take your time: there is no clock. Your report card notes which questions took you long.</li>
        <li>Answer in any order. Flag a question to come back to it.</li>
        <li>Everything you write is saved. You can leave and go on later, also on another device.</li>
        <li>You take the test once. The answers and your marks come after you’ve handed it in.</li>
      </ul>
      <Button variant="primary" size="lg" busy={busy} disabled={busy} onClick={onStart}>Open the booklet</Button>
    </div>
  );
}
