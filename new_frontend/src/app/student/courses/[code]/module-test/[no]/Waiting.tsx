import React from 'react';
import { Pen } from '@/app/components/Pen';
import StepReward from '@/app/components/StepReward';
import type { StepReward as Reward } from '@/lib/api/types';
import styles from './Waiting.module.css';

/** While the written answers are being marked: each one is a sheet that gets its tick when it is done. */
export default function Waiting({ marked, written, reward }: { marked: number; written: number; reward: Reward | null }) {
  return (
    <div className={styles.waiting}>
      <h1>Handed in. Pens down!</h1>
      <ol className={styles.pile} aria-hidden="true">
        {Array.from({ length: written }, (_, i) => (
          <li key={i} className={i < marked ? styles.done : i === marked ? styles.now : undefined}>
            {i < marked && <Pen mark="tick" />}
            {i === marked && <span className={styles.nib} />}
          </li>
        ))}
      </ol>
      <p role="status" className={styles.count}>{marked === 0 ? `Your ${written} written ${written === 1 ? 'answer is' : 'answers are'} being marked.` : `${marked} of ${written} written answers marked.`}</p>
      <p>This can take a few minutes. You don’t have to wait here: your report card will be on the roadmap.</p>
      {reward && <StepReward reward={reward} />}
    </div>
  );
}
