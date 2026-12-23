import React from 'react';
import styles from './AvatarOrInitials.module.css';

function initialsOf(name: string): string {
  const parts = name.replace(/^(dr|prof|mr|mrs|ms)\.?\s+/i, '').split(/[\s@._-]+/).filter(Boolean);
  return ((parts[0]?.[0] ?? '?') + (parts[1]?.[0] ?? '')).toUpperCase();
}

/** Decorative: the name is always written next to it or in the link's label. */
export default function AvatarOrInitials({ name = '', size = 34 }: { name?: string; size?: number }) {
  return (
    <span className={styles.avatar} style={{ width: size, height: size, fontSize: Math.round(size * 0.4) }} aria-hidden="true">
      {initialsOf(name)}
    </span>
  );
}
