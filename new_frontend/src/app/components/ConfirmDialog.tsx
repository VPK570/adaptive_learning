"use client";

import React, { useId, useState } from 'react';
import { Trash2 } from 'lucide-react';
import Modal from './Modal';
import fieldStyles from './FormField.module.css';
import styles from './ConfirmDialog.module.css';

/**
 * A destructive-action confirm built on Modal. With `confirmText` the user must type that
 * value (e.g. a course code) before the confirm button enables.
 */
export default function ConfirmDialog({
  isOpen,
  onClose,
  onConfirm,
  title,
  children,
  confirmLabel = 'Delete',
  busyLabel = 'Deleting…',
  busy = false,
  error = '',
  confirmText,
}: {
  isOpen: boolean;
  onClose: () => void;
  onConfirm: () => void;
  title: string;
  children: React.ReactNode;
  confirmLabel?: string;
  busyLabel?: string;
  busy?: boolean;
  error?: string;
  confirmText?: string;
}) {
  const formId = useId();
  const inputId = useId();
  const [typed, setTyped] = useState('');
  // Start empty each time the dialog opens.
  const [wasOpen, setWasOpen] = useState(isOpen);
  if (wasOpen !== isOpen) {
    setWasOpen(isOpen);
    if (isOpen) setTyped('');
  }

  const matches = !confirmText || typed.trim().toUpperCase() === confirmText.toUpperCase();

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (busy || !matches) return;
    onConfirm();
  };

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title={title}
      busy={busy}
      footer={
        <>
          <button type="button" className={styles.cancelBtn} onClick={onClose} disabled={busy}>Cancel</button>
          <button type="submit" form={formId} className={styles.dangerBtn} disabled={busy || !matches} aria-busy={busy}>
            {busy ? busyLabel : confirmLabel}
          </button>
        </>
      }
    >
      <form id={formId} className={styles.body} onSubmit={submit} noValidate>
        {error && <p className={styles.error} role="alert">{error}</p>}
        {children}
        {confirmText && (
          <div className={fieldStyles.fieldWrapper}>
            <label htmlFor={inputId} className={fieldStyles.label}>
              Type <strong className={styles.code}>{confirmText}</strong> to confirm
            </label>
            <input
              id={inputId}
              className={fieldStyles.input}
              value={typed}
              onChange={e => setTyped(e.target.value)}
              autoComplete="off"
              spellCheck={false}
              disabled={busy}
            />
          </div>
        )}
      </form>
    </Modal>
  );
}

/** Small trash-can button for list rows and cards. */
export function DeleteIconButton({ label, onClick, disabled = false, className = '' }: {
  label: string;
  onClick: () => void;
  disabled?: boolean;
  className?: string;
}) {
  return (
    <button
      type="button"
      className={`${styles.iconBtn} ${className}`}
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      title={label}
    >
      <Trash2 size={16} aria-hidden="true" />
    </button>
  );
}
