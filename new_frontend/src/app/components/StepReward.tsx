import React from 'react';
import type { StepReward as Reward } from '@/lib/api/types';
import Tally from './Tally';
import styles from './StepReward.module.css';

/** After "for ..." when it earned something, and after "You’ve ..." when it didn't. */
const WORK: Record<Reward['step'], [string, string]> = {
  read: ['reading this unit', 'read this unit'],
  flashcards: ['finishing the flashcards', 'finished the flashcards'],
  quiz: ['finishing the quiz', 'finished the quiz'],
  module_test: ['finishing the module test', 'finished the module test'],
};

/**
 * A step of the roadmap has just paid out (#210): the teacher sticks a star on it and draws today's stroke in
 * the tally of days. Only show it for the answer that finished the step, so that it happens once.
 */
export default function StepReward({ reward }: { reward: Reward }) {
  const { step, xp_awarded: xp, streak_days: days, capped } = reward;
  return (
    <div className={styles.reward}>
      {xp > 0 && (
        <span className={styles.star} aria-hidden="true">
          <svg viewBox="0 0 100 100">
            <path d="M50 6C53 6 60 29 64 32.500C68 36 92 36 94 40C96 44 77 58 75.500 63C74 68 82 90 78 93C74 96 55 82 50 82C45 82 26 96 22 93C18 90 26 68 24.500 63C23 58 4 44 6 40C8 36 32 36 36 32.500C40 29 47 6 50 6Z" />
          </svg>
          <span>+{xp}</span>
        </span>
      )}
      <div>
        <p className={styles.what}>{xp > 0 ? `${xp} XP for ${WORK[step][0]}` : `You’ve ${WORK[step][1]}`}</p>
        {capped && <p className={styles.small}>That’s all the XP for today in this course. Your progress still counts.</p>}
        {days > 0 && (
          <p className={styles.days}>
            <Tally count={days} drawLast />
            <span>{days === 1 ? 'Day 1 of a new streak' : `${days} days in a row`}</span>
          </p>
        )}
      </div>
    </div>
  );
}
