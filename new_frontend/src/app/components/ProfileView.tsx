"use client";

import React, { useEffect, useState } from 'react';
import AppShell from './AppShell';
import FormField from './FormField';
import { usersApi } from '@/lib/api/users';
import type { User } from '@/lib/api/types';
import { useToast } from './ToastContext';
import styles from './ProfileView.module.css';

export default function ProfileView({ role, title }: { role: 'student' | 'faculty' | 'admin'; title: string }) {
  const [profile, setProfile] = useState<User | null>(null);
  const [name, setName] = useState('');
  const [saving, setSaving] = useState(false);
  const { showToast } = useToast();

  const [loadError, setLoadError] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let cancelled = false;
    usersApi.getMe()
      .then(p => {
        if (cancelled) return;
        setProfile(p);
        setName(p.name);
      })
      .catch(() => {
        if (!cancelled) setLoadError(true);
      });
    return () => { cancelled = true; };
  }, [reloadKey]);

  const handleSave = async () => {
    setSaving(true);
    try {
      const updated = await usersApi.updateMe({ name });
      setProfile(updated);
      showToast('Profile updated', 'success');
    } catch {
      showToast('Failed to update profile', 'error');
    } finally {
      setSaving(false);
    }
  };

  return (
    <AppShell navRole={role} activeNavKey="profile">
      <div className={styles.container}>
        <header className={styles.header}>
          <h1 className={styles.pageTitle}>{title}</h1>
          <p className={styles.pageSubtitle}>Manage your account information.</p>
        </header>

        {profile ? (
          <div className={styles.card}>
            <div className={styles.readRow}>
              <span className={styles.label}>Email</span>
              <span className={styles.value}>{profile.email}</span>
            </div>
            <div className={styles.readRow}>
              <span className={styles.label}>Role</span>
              <span className={styles.value}>{profile.role}</span>
            </div>
            <FormField label="Display Name" value={name} onChange={e => setName(e.target.value)} />
            <button className={styles.saveBtn} onClick={handleSave} disabled={saving}>
              {saving ? 'Saving...' : 'Save Changes'}
            </button>
          </div>
        ) : loadError ? (
          <div className={styles.card} role="alert">
            <p className={styles.loading}>Could not load your profile.</p>
            <button className={styles.saveBtn} onClick={() => { setLoadError(false); setReloadKey(k => k + 1); }}>Retry</button>
          </div>
        ) : (
          <p className={styles.loading}>Loading profile...</p>
        )}
      </div>
    </AppShell>
  );
}
