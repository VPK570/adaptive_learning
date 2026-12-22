import React from 'react';
import { X } from 'lucide-react';
import styles from './RemovableSection.module.css';

export default function RemovableSection({ title, onRemove, children }: {
  title: string;
  onRemove?: () => void;
  children?: React.ReactNode;
}) {
  return (
    <div className={styles.section}>
      <div className={styles.header}>
        <h3 className={styles.title}>{title}</h3>
        {onRemove && (
          <button type="button" className={styles.removeBtn} onClick={onRemove} aria-label={`Remove ${title}`} title={`Remove ${title}`}>
            <X size={18} />
          </button>
        )}
      </div>
      <div className={styles.content}>
        {children}
      </div>
    </div>
  );
}
