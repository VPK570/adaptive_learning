import React from 'react';
import styles from './RadialProgress.module.css';

export default function RadialProgress({ percent = 0, label = 'Overall' }: { percent?: number; label?: string }) {
  const radius = 60;
  const stroke = 12;
  // The stroke is centred on the circle's path, so only half of it sits outside the radius.
  const normalizedRadius = radius - stroke / 2;
  const circumference = normalizedRadius * 2 * Math.PI;
  const value = Number.isFinite(percent) ? Math.min(100, Math.max(0, Math.round(percent))) : 0;
  const strokeDashoffset = circumference - (value / 100) * circumference;

  return (
    <div
      className={styles.radialContainer}
      role="progressbar"
      aria-valuenow={value}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-label={label}
    >
      <svg
        height={radius * 2}
        width={radius * 2}
        className={styles.svg}
        aria-hidden="true"
      >
        <circle
          className={styles.track}
          strokeWidth={stroke}
          r={normalizedRadius}
          cx={radius}
          cy={radius}
        />
        <circle
          className={styles.fill}
          strokeWidth={stroke}
          strokeDasharray={circumference + ' ' + circumference}
          style={{ strokeDashoffset }}
          strokeLinecap={value > 0 ? 'round' : 'butt'}
          r={normalizedRadius}
          cx={radius}
          cy={radius}
        />
      </svg>
      <div className={styles.content} aria-hidden="true">
        <span className={styles.percent}>{value}%</span>
        <span className={styles.label}>{label}</span>
      </div>
    </div>
  );
}
