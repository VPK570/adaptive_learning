"use client";

import React, { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import FormField from './FormField';
import { Button } from './ui';
import { usersApi } from '@/lib/api/users';
import { useAuthStore } from '@/lib/store/authStore';
import { getErrorMessage } from '@/lib/errors';
import { useToast } from './ToastContext';
import styles from './ProfileView.module.css';

const MIN_LENGTH = 8;
const MAX_BYTES = 72; // bcrypt ignores anything longer; the backend rejects it

function newPasswordError(pw: string, current: string): string | undefined {
  if (!pw) return undefined;
  if (pw.length < MIN_LENGTH) return `Use at least ${MIN_LENGTH} characters.`;
  if (new TextEncoder().encode(pw).length > MAX_BYTES) return 'That password is too long.';
  if (!pw.trim()) return 'Password can’t be only spaces.';
  if (current && pw === current) return 'Choose a password different from the current one.';
  return undefined;
}

export default function ChangePasswordCard() {
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [confirm, setConfirm] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const { showToast } = useToast();

  const nextError = newPasswordError(next, current);
  const confirmError = confirm && confirm !== next ? 'Passwords don’t match.' : undefined;
  const canSubmit = !!current && !!next && !!confirm && !nextError && !confirmError;

  const mutation = useMutation({
    mutationFn: () => usersApi.changePassword(current, next),
    onSuccess: ({ access_token }) => {
      // The old token is now revoked server-side; keep this tab signed in with the new one.
      useAuthStore.setState({ token: access_token });
      setCurrent(''); setNext(''); setConfirm(''); setSubmitted(false);
      showToast('Password changed. Other devices have been signed out.', 'success');
    },
    onError: (err) => showToast(getErrorMessage(err, 'Couldn’t change your password'), 'error'),
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitted(true);
    if (!canSubmit || mutation.isPending) return;
    mutation.mutate();
  };

  return (
    <form className={styles.form} onSubmit={handleSubmit} noValidate aria-labelledby="change-password-title">
      <div>
        <h2 id="change-password-title" className={styles.sectionTitle}>Change password</h2>
        <p className={styles.hint}>Changing it signs you out on every other device.</p>
      </div>
      <FormField
        label="Current password"
        type="password"
        name="current-password"
        autoComplete="current-password"
        value={current}
        onChange={e => setCurrent(e.target.value)}
        error={submitted && !current ? 'Enter your current password.' : undefined}
      />
      <FormField
        label="New password"
        type="password"
        name="new-password"
        autoComplete="new-password"
        value={next}
        onChange={e => setNext(e.target.value)}
        hint={`At least ${MIN_LENGTH} characters.`}
        error={nextError ?? (submitted && !next ? 'Enter a new password.' : undefined)}
      />
      <FormField
        label="Confirm new password"
        type="password"
        name="confirm-password"
        autoComplete="new-password"
        value={confirm}
        onChange={e => setConfirm(e.target.value)}
        error={confirmError ?? (submitted && !confirm ? 'Re-enter the new password.' : undefined)}
      />
      <Button type="submit" busy={mutation.isPending} disabled={mutation.isPending}>Change password</Button>
    </form>
  );
}
