import React from 'react';

import styles from './DataTable.module.css';

export default function DataTable({ 
  columns, 
  data, 
  onViewAll = undefined,
  viewAllLabel = 'View All'
}: {
  columns: { key: string; label: string; render?: (val: any, row: any) => React.ReactNode }[];
  data: any[];
  onViewAll?: () => void;
  viewAllLabel?: string;
}) {
  // columns: [{ key: 'name', label: 'Name' }, ...]
  
  return (
    <div className={styles.tableContainer}>
      <div className={styles.tableWrapper}>
        <table className={styles.table}>
          <thead>
            <tr>
              {columns.map(col => (
                <th key={col.key} className={styles.th}>{col.label}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data.length === 0 ? (
              <tr>
                <td colSpan={columns.length} style={{ textAlign: 'center', padding: 'var(--space-10)', color: 'var(--color-on-surface-variant)', font: 'var(--text-body-md)' }}>
                  No data yet.
                </td>
              </tr>
            ) : (
              data.map((row, i) => (
                <tr key={row.id || i} className={styles.tr}>
                  {columns.map(col => (
                    <td key={col.key} className={styles.td}>
                      {col.render ? col.render(row[col.key], row) : row[col.key]}
                    </td>
                  ))}
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
      {onViewAll && (
        <div className={styles.footer}>
          <button className={styles.viewAllBtn} onClick={onViewAll}>
            {viewAllLabel}
          </button>
        </div>
      )}
    </div>
  );
}
