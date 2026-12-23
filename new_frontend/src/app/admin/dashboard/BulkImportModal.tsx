"use client";

import React, { useId, useState } from 'react';
import axios from 'axios';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import Modal from '@/app/components/Modal';
import { Button, Notice } from '@/app/components/ui';
import { useToast } from '@/app/components/ToastContext';
import { adminApi, type BulkRowError } from '@/lib/api/admin';
import { saveBlob } from '@/lib/api/paper';
import { getErrorMessage } from '@/lib/errors';
import styles from './Admin.module.css';

// Limits mirror BULK_MAX_BYTES / BULK_MAX_ROWS in backend/app/routers/admin.py.
const MAX_BYTES = 1024 * 1024;
const MAX_ROWS = 500;
const TEMPLATE = 'email,password,name,role\r\n';

function rowErrors(err: unknown): BulkRowError[] {
  const errors = axios.isAxiosError(err) ? (err.response?.data as { errors?: unknown } | undefined)?.errors : undefined;
  return Array.isArray(errors) ? errors : [];
}

/** Create many accounts from a CSV. The server creates all of them or none. */
export default function BulkImportModal({ onClose }: { onClose: () => void }) {
  const inputId = useId();
  const [file, setFile] = useState<File | null>(null);
  const queryClient = useQueryClient();
  const { showToast } = useToast();

  const mutation = useMutation({
    mutationFn: (f: File) => adminApi.bulkCreateUsers(f),
    onSuccess: ({ created }) => {
      queryClient.invalidateQueries({ queryKey: ['admin-users'] });
      queryClient.invalidateQueries({ queryKey: ['admin-stats'] });
      showToast(`Added ${created} ${created === 1 ? 'person' : 'people'}`, 'success');
      onClose();
    },
  });
  const badRows = rowErrors(mutation.error);
  const tooBig = !!file && file.size > MAX_BYTES;

  return (
    <Modal isOpen onClose={onClose} title="Import people from CSV" busy={mutation.isPending}>
      <form
        className={styles.formStack}
        onSubmit={e => { e.preventDefault(); if (file && !tooBig && !mutation.isPending) mutation.mutate(file); }}
      >
        <p className={styles.confirmText}>
          The first line names the columns: <code>email</code> and <code>password</code>, plus <code>name</code> and{' '}
          <code>role</code> if you want them. Role is student unless you say faculty or admin. Up to {MAX_ROWS} users per file.{' '}
          <button
            type="button"
            className={styles.linkBtn}
            onClick={() => saveBlob(new Blob([TEMPLATE], { type: 'text/csv' }), 'users-template.csv')}
          >
            Download a template
          </button>
        </p>
        <div className={styles.field}>
          <label className={styles.label} htmlFor={inputId}>CSV file</label>
          <input
            id={inputId}
            type="file"
            accept=".csv,text/csv"
            disabled={mutation.isPending}
            // Clearing first lets the same file be picked again after it was fixed on disk.
            onClick={e => { e.currentTarget.value = ''; setFile(null); }}
            onChange={e => { setFile(e.target.files?.[0] ?? null); mutation.reset(); }}
          />
        </div>
        {tooBig && <Notice>That file is larger than 1 MB. Split it into smaller files.</Notice>}
        {mutation.isError && (
          <div role="alert" className={styles.formStack}>
            <Notice>{getErrorMessage(mutation.error, 'Couldn’t import the file.')}</Notice>
            {badRows.length > 0 && (
              <ul className={styles.importErrors} tabIndex={0} aria-label="Rows to fix">
                {badRows.map(r => (
                  <li key={r.line}>
                    <strong>Line {r.line}</strong>{r.email ? ` (${r.email})` : ''}: {r.errors.join('; ')}
                  </li>
                ))}
              </ul>
            )}
            {badRows.length > 0 && <p className={styles.hint}>Fix the file, then choose it again.</p>}
          </div>
        )}
        {mutation.isPending && <p className={styles.hint} role="status">Creating accounts. A full file can take a minute.</p>}
        <div className={styles.modalActions}>
          <Button onClick={onClose} disabled={mutation.isPending}>Cancel</Button>
          <Button type="submit" variant="primary" busy={mutation.isPending} disabled={!file || tooBig || mutation.isPending}>Import people</Button>
        </div>
      </form>
    </Modal>
  );
}
