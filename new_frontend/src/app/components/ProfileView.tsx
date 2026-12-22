"use client";

import React, { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import AppShell from './AppShell';
import FormField from './FormField';
import { usersApi } from '@/lib/api/users';
import { useAuthStore } from '@/lib/store/authStore';
import { getErrorMessage } from '@/lib/errors';
import { useToast } from './ToastContext';
import styles from './ProfileView.module.css';

const MAX_NAME_LENGTH = 100;

export default function ProfileView({ role, title }: { role: 'student' | 'faculty' | 'admin'; title: string }) {
  // null = untouched, so the field shows the loaded value until the user edits it.
  const [draftName, setDraftName] = useState<string | null>(null);
  const { showToast } = useToast();
  const queryClient = useQueryClient();

  const { data: profile, isLoading, isError, error, refetch, isFetching } = useQuery({
    queryKey: ['users', 'me'],
    queryFn: () => usersApi.getMe(),
  });

  const name = draftName ?? profile?.name ?? '';
  const trimmed = name.trim();
  const unchanged = !!profile && trimmed === (profile.name ?? '').trim();

  const saveMutation = useMutation({
    mutationFn: (newName: string) => usersApi.updateMe({ name: newName }),
    onSuccess: (updated) => {
      queryClient.setQueryData(['users', 'me'], updated);
      setDraftName(null);
      // Keep the top bar / greeting in sync without a re-login.
      const current = useAuthStore.getState().user;
      if (current) useAuthStore.setState({ user: { ...current, name: updated.name } });
      showToast('Profile updated', 'success');
    },
    onError: (err) => showToast(getErrorMessage(err, 'Failed to update profile'), 'error'),
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!trimmed || unchanged || saveMutation.isPending) return;
    saveMutation.mutate(trimmed);
  };

  return (
    <AppShell navRole={role} activeNavKey="profile">
      <div className={styles.container}>
        <header className={styles.header}>
          <h1 className={styles.pageTitle}>{title}</h1>
          <p className={styles.pageSubtitle}>Manage your account information.</p>
        </header>

        {profile ? (
          <form className={styles.card} onSubmit={handleSubmit} noValidate>
            <div className={styles.readRow}>
              <span className={styles.label}>Email</span>
              <span className={styles.value}>{profile.email}</span>
            </div>
            <div className={styles.readRow}>
              <span className={styles.label}>Role</span>
              <span className={`${styles.value} ${styles.capitalize}`}>{profile.role}</span>
            </div>
            <FormField
              label="Display Name"
              name="name"
              autoComplete="name"
              value={name}
              maxLength={MAX_NAME_LENGTH}
              onChange={e => setDraftName(e.target.value)}
              error={draftName !== null && !trimmed ? 'Name can’t be empty.' : undefined}
            />
            <button
              type="submit"
              className={styles.saveBtn}
              disabled={saveMutation.isPending || !trimmed || unchanged}
            >
              {saveMutation.isPending ? 'Saving...' : 'Save Changes'}
            </button>
          </form>
        ) : isError ? (
          <div className={styles.card} role="alert">
            <p className={styles.loading}>{getErrorMessage(error, 'Couldn’t load your profile.')}</p>
            <button type="button" className={styles.saveBtn} onClick={() => refetch()} disabled={isFetching}>
              {isFetching ? 'Retrying...' : 'Retry'}
            </button>
          </div>
        ) : isLoading ? (
          <p className={styles.loading} role="status">Loading profile...</p>
        ) : null}
      </div>
    </AppShell>
  );
}
