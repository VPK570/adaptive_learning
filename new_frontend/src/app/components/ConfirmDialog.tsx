"use client";

import React, { useId, useState } from 'react';
import Modal from './Modal';
import { Button, Notice } from './ui';
import FormField from './FormField';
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
  busy?: boolean;
  error?: string;
  confirmText?: string;
}) {
  const formId = useId();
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
          <Button onClick={onClose} disabled={busy}>Cancel</Button>
          <Button type="submit" form={formId} variant="danger" busy={busy} disabled={busy || !matches}>{confirmLabel}</Button>
        </>
      }
    >
      <form id={formId} className={styles.body} onSubmit={submit} noValidate>
        {error && <Notice>{error}</Notice>}
        {children}
        {confirmText && (
          <FormField
            label={<>Type <strong>{confirmText}</strong> to confirm</>}
            value={typed}
            onChange={e => setTyped(e.target.value)}
            autoComplete="off"
            spellCheck={false}
            disabled={busy}
          />
        )}
      </form>
    </Modal>
  );
}
