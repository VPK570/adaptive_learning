import React from 'react';
import styles from './Badge.module.css';

export default function Badge({ 
  variant = 'solid', 
  color = 'primary', // primary, secondary, error, role-admin, role-professor, role-student
  children,
  icon: Icon = undefined
}: { variant?: string; color?: string; children: any; icon?: any }) {
  // variants: 'solid' | 'outline-pill' | 'mono-chip' | 'pulse' | 'role'

  const badgeClass = `${styles.badge} ${styles[variant]} ${styles[color]}`;

  return (
    <span className={badgeClass}>
      {Icon && <Icon size={14} className={styles.icon} />}
      <span className={styles.label}>{children}</span>
    </span>
  );
}
