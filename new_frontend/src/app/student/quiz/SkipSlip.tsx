import React from 'react';
import { Pen } from '@/app/components/Pen';
import type { RoadmapUnit, SkipResult, Step } from '@/lib/api/types';
import styles from './SkipSlip.module.css';

const STEPS: [Step, string][] = [['read', 'Read the pages'], ['flashcards', 'Two rounds of flashcards'], ['quiz', 'The unit’s quiz']];

/**
 * The slip that gets a student out of a unit (#207). It lists the unit's work; passing the quiz crosses it
 * off and stamps the slip. Failing leaves it as it was, with the next thing to do circled.
 */
export default function SkipSlip({ title, steps, result, fresh = false }: {
  title: string;
  /** Where the student is in the unit, before the quiz. */
  steps?: RoadmapUnit['steps'];
  result?: SkipResult & { score: number; total: number };
  /** The quiz has just been handed in: stamp it in front of the student. */
  fresh?: boolean;
}) {
  const passed = result?.passed;
  const next = result && !passed ? STEPS.find(([step]) => steps?.[step] !== 'done')?.[0] : undefined;
  return (
    <div className={`${styles.slip} ${passed && fresh ? styles.fresh : ''}`}>
      <p className={styles.unit}>{title}</p>
      <ol className={styles.steps}>
        {STEPS.map(([step, label]) => {
          const done = steps?.[step] === 'done' || (passed && step === 'quiz');
          const skipped = passed && !done;
          return (
            <li key={step} className={skipped ? styles.skipped : undefined}>
              <span className={styles.box}>{done && <Pen mark="tick" />}</span>
              <span className={step === next ? styles.next : undefined}>
                {skipped ? <s>{label}</s> : label}
                {(done || skipped || step === next) && <span className="sr-only">, {done ? 'done' : skipped ? 'skipped' : 'next'}</span>}
              </span>
            </li>
          );
        })}
      </ol>
      {result && (
        <div className={styles.tally}>
          <ol aria-hidden="true">
            {Array.from({ length: result.total }, (_, i) => (
              <li key={i} className={i + 1 === result.needed ? styles.line : undefined}>{i < result.score && <Pen mark="tick" />}</li>
            ))}
          </ol>
          <p>{result.score} of {result.total} right, {result.needed} needed</p>
        </div>
      )}
      <div className={passed ? styles.stamp : styles.empty} aria-hidden="true">
        {passed ? <><strong>Skipped</strong><span>I knew this</span></> : <span>Stamp</span>}
      </div>
    </div>
  );
}
