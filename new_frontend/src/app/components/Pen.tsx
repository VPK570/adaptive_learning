import React from 'react';
import styles from './Pen.module.css';

export type PenMark = 'tick' | 'cross' | 'loop' | 'ring';

const PATHS: Record<PenMark, string[]> = {
  tick: ['M4 13.500C6 15 7.800 17.300 9 20C11.500 13 15.500 7.500 21 3.500'],
  cross: ['M5 5.500C9.500 9 14.500 14 19.500 19.500', 'M19 4.500C14 9 9.500 14 5 20'],
  loop: ['M15 2.500C6 1 2.500 10 2.500 31C2.500 50 6 58.500 12.500 58C19 57.500 21.800 47 21.500 29C21.200 11 17 1.500 8 5'],
  ring: ['M16 -2C5 -4 -4 3 -3.500 13C-3 23 5 27.500 13 27C22 26.500 28 20 27.500 11C27 2 20 -3.500 9 -1.500'],
};

/** A mark made by hand: a green tick, a red cross, a green loop two lines high, or a ring to go around another mark. Say what it means in text too. */
export function Pen({ mark, className = '' }: { mark: PenMark; className?: string }) {
  return (
    <svg className={`${styles.pen} ${styles[mark] ?? ''} ${className}`} viewBox={mark === 'loop' ? '0 0 24 60' : '0 0 24 24'} aria-hidden="true">
      {PATHS[mark].map(d => <path key={d} d={d} pathLength={1} />)}
    </svg>
  );
}
