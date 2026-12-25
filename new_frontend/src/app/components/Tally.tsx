import React from 'react';
import styles from './Tally.module.css';

/** More strokes than this are no quicker to read than the number beside them. */
const MOST = 30;
const TILT = [1.2, -1.6, 0.6, -0.8];

/**
 * Strokes in bundles of five, as they are kept on a board: |||| with a fifth one across. Always say the number
 * in text too. With `drawLast` the last stroke is drawn in front of the reader.
 */
export default function Tally({ count, drawLast = false, className = '' }: { count: number; drawLast?: boolean; className?: string }) {
  const shown = Math.min(count, MOST);
  return (
    <span className={`${styles.tally} ${drawLast ? styles.draw : ''} ${className}`} aria-hidden="true">
      {Array.from({ length: Math.ceil(shown / 5) }, (_, bundle) => {
        const strokes = Math.min(5, shown - bundle * 5);
        return (
          <svg key={bundle} viewBox={`0 0 ${strokes === 5 ? 34 : strokes * 7 + 1} 24`} style={{ width: strokes === 5 ? 34 : strokes * 7 + 1 }}>
            {Array.from({ length: Math.min(4, strokes) }, (_, i) => {
              const x = 7 + i * 6.5 - (strokes === 5 ? 0 : 3);
              const lean = TILT[(i + bundle) % 4];
              return <path key={i} pathLength={1} d={`M${x + lean} 3C${x} 9 ${x + lean / 2} 15 ${x - lean} 21`} />;
            })}
            {strokes === 5 && <path pathLength={1} d="M2 17C11 14 21 10 32 6" />}
          </svg>
        );
      })}
    </span>
  );
}
