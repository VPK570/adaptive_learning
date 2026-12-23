import React from 'react';

import { Button } from './ui';
import styles from './DataTable.module.css';

export default function DataTable({
  columns,
  data,
  onViewAll = undefined,
  viewAllLabel = 'View all',
  isLoading = false,
  error = undefined,
  onRetry = undefined,
  emptyMessage = 'No data yet.',
  ariaLabel = undefined,
  rowKey = undefined,
  skeletonRows = 4,
}: {
  columns: { key: string; label: string; /** Row buttons: on a phone they sit in the row's top corner. */ actions?: boolean; render?: (val: any, row: any) => React.ReactNode }[];
  data: any[];
  onViewAll?: () => void;
  viewAllLabel?: string;
  /** Show placeholder rows instead of the empty message while the first load is in flight. */
  isLoading?: boolean;
  /** When set, replaces the rows with this message (and a Retry button if onRetry is given). */
  error?: string;
  onRetry?: () => void;
  emptyMessage?: React.ReactNode;
  ariaLabel?: string;
  rowKey?: (row: any) => string | number;
  skeletonRows?: number;
}) {
  const keyFor = (row: any, i: number) => (rowKey ? rowKey(row) : row?.id ?? i);

  let body: React.ReactNode;
  if (isLoading) {
    body = Array.from({ length: skeletonRows }).map((_, i) => (
      <tr key={`sk-${i}`} aria-hidden="true">
        {columns.map(col => (
          <td key={col.key} className={styles.td}>
            <span className={styles.skeleton} />
          </td>
        ))}
      </tr>
    ));
  } else if (error) {
    body = (
      <tr>
        <td colSpan={columns.length} className={styles.stateCell}>
          <span role="alert">{error}</span>
          {onRetry && (
            <Button size="sm" onClick={onRetry}>Try again</Button>
          )}
        </td>
      </tr>
    );
  } else if (data.length === 0) {
    body = (
      <tr>
        <td colSpan={columns.length} className={styles.stateCell}>{emptyMessage}</td>
      </tr>
    );
  } else {
    body = data.map((row, i) => (
      <tr key={keyFor(row, i)}>
        {columns.map(col => (
          <td key={col.key} className={`${styles.td} ${col.actions ? styles.actions : ''}`} data-label={col.label || undefined}>
            {col.render ? col.render(row[col.key], row) : row[col.key]}
          </td>
        ))}
      </tr>
    ));
  }

  return (
    <div className={styles.tableContainer}>
      <div className={styles.tableWrapper}>
        <table className={styles.table} aria-label={ariaLabel} aria-busy={isLoading || undefined}>
          <thead>
            <tr>
              {columns.map((col, i) => (
                <th key={`${col.key}-${i}`} scope="col" className={styles.th}>{col.label}</th>
              ))}
            </tr>
          </thead>
          <tbody>{body}</tbody>
        </table>
      </div>
      {onViewAll && (
        <div className={styles.footer}>
          <Button size="sm" variant="quiet" onClick={onViewAll}>{viewAllLabel}</Button>
        </div>
      )}
    </div>
  );
}
