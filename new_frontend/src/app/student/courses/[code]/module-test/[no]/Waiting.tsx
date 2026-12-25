import React from 'react';
import StepReward from '@/app/components/StepReward';
import type { StepReward as Reward } from '@/lib/api/types';
import styles from './Waiting.module.css';

/** After handing in, while the written answers are being marked. */
export default function Waiting({ reward }: { reward: Reward | null }) {
  return (
    <div className={styles.waiting}>
      <h1>Handed in. Pens down!</h1>
      <p role="status">Your answers are being marked. You can leave this page: your report card will be on the roadmap.</p>
      {reward && <StepReward reward={reward} />}
    </div>
  );
}
