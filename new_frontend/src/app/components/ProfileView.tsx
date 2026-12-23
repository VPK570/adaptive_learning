"use client";

import React, { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { LogOut } from 'lucide-react';
import AppShell, { type Role } from './AppShell';
import ThemePicker from './ThemePicker';
import { Button, Loading, Notice, PageHead } from './ui';
import FormField from './FormField';
import ChangePasswordCard from './ChangePasswordCard';
import { usersApi } from '@/lib/api/users';
import { useAuthStore } from '@/lib/store/authStore';
import { getErrorMessage } from '@/lib/errors';
import { useToast } from './ToastContext';
import styles from './ProfileView.module.css';

const MAX_NAME_LENGTH = 100;

export default function ProfileView({ role }: { role: Role }) {
  // null = untouched, so the field shows the loaded value until the user edits it.
  const [draftName, setDraftName] = useState<string | null>(null);
  const { showToast } = useToast();
  const logout = useAuthStore(s => s.logout);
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
      // Keep the sidebar and greeting in sync without a re-login.
      const current = useAuthStore.getState().user;
      if (current) useAuthStore.setState({ user: { ...current, name: updated.name } });
      showToast('Changes saved', 'success');
    },
    onError: (err) => showToast(getErrorMessage(err, 'Couldn’t save your changes'), 'error'),
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!trimmed || unchanged || saveMutation.isPending) return;
    saveMutation.mutate(trimmed);
  };

  return (
    <AppShell role={role} nav="profile">
      <PageHead title="Profile" />

      {isError && !profile ? (
        <Notice onRetry={() => refetch()} retrying={isFetching}>{getErrorMessage(error, 'Couldn’t load your profile.')}</Notice>
      ) : isLoading ? (
        <Loading label="Loading profile" lines={5} />
      ) : profile && (
        <div className={styles.columns}>
          <form className={styles.form} onSubmit={handleSubmit} noValidate aria-labelledby="account-title">
            <h2 id="account-title" className={styles.sectionTitle}>Your account</h2>
            <dl className={styles.facts}>
              <div><dt>Email</dt><dd>{profile.email}</dd></div>
              <div><dt>Role</dt><dd className={styles.role}>{profile.role}</dd></div>
            </dl>
            <FormField
              label="Display name"
              name="name"
              autoComplete="name"
              value={name}
              maxLength={MAX_NAME_LENGTH}
              onChange={e => setDraftName(e.target.value)}
              error={draftName !== null && !trimmed ? 'Name can’t be empty.' : undefined}
            />
            <Button type="submit" variant="primary" busy={saveMutation.isPending} disabled={saveMutation.isPending || !trimmed || unchanged}>
              Save changes
            </Button>
          </form>
          <ChangePasswordCard />
        </div>
      )}

      <section className={styles.device} aria-label="This device">
        <ThemePicker surface="paper" />
        <Button onClick={() => logout()}><LogOut size={18} aria-hidden="true" />Sign out</Button>
      </section>
    </AppShell>
  );
}
