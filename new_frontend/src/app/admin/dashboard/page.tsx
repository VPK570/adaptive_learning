"use client";

import React, { useState } from 'react';
import AppShell from '@/app/components/AppShell';
import StatTile from '@/app/components/StatTile';
import DataTable from '@/app/components/DataTable';
import Badge from '@/app/components/Badge';
import AvatarOrInitials from '@/app/components/AvatarOrInitials';
import Modal from '@/app/components/Modal';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { adminApi, type AdminUser } from '@/lib/api/admin';
import { useAuthStore } from '@/lib/store/authStore';
import { useToast } from '@/app/components/ToastContext';
import styles from './Admin.module.css';

const userColumns = [
  {
    key: 'name', label: 'User',
    render: (val: string, row: AdminUser) => (
      <div className={styles.userCell}>
        <AvatarOrInitials name={row.name} />
        <div className={styles.userInfo}>
          <span className={styles.userName}>{val}</span>
          <span className={styles.userEmail}>{row.email}</span>
        </div>
      </div>
    ),
  },
  {
    key: 'role', label: 'Role',
    render: (val: string) => <Badge variant="role" color={val}>{val}</Badge>,
  },
  {
    key: 'status', label: 'Status',
    render: (val: string) => (
      <span className={`${styles.statusDot} ${val === 'active' ? styles.active : styles.offline}`}>
        {val}
      </span>
    ),
  },
];

export default function AdminDashboard() {
  const _user = useAuthStore(s => s.user);
  const user = _user ? { ..._user, initials: (_user.name?.split(' ').map((s: string) => s[0]).join('') || 'U').toUpperCase() } : null;
  const [activeTab, setActiveTab] = useState('overview');
  const [showCreateModal, setShowCreateModal] = useState(false);
  const [newEmail, setNewEmail] = useState('');
  const [newName, setNewName] = useState('');
  const [newRole, setNewRole] = useState<'student' | 'faculty' | 'admin'>('student');
  const [newPassword, setNewPassword] = useState('');
  const [createError, setCreateError] = useState('');
  const queryClient = useQueryClient();
  const { showToast } = useToast();

  const createMutation = useMutation({
    mutationFn: () => adminApi.createUser({
      email: newEmail.trim(),
      password: newPassword,
      role: newRole,
      name: newName.trim() || undefined,
    }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-users'] });
      queryClient.invalidateQueries({ queryKey: ['admin-stats'] });
      setShowCreateModal(false);
      setNewEmail('');
      setNewName('');
      setNewRole('student');
      setNewPassword('');
      setCreateError('');
      showToast('User provisioned', 'success');
    },
    onError: (err: unknown) => {
      const msg = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail || 'Failed to create user';
      setCreateError(msg);
    },
  });

  const toggleStatusMutation = useMutation({
    mutationFn: (row: AdminUser) => adminApi.updateUser(row.id, { is_active: row.status !== 'active' }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-users'] });
      showToast('User status updated', 'success');
    },
    onError: () => showToast('Failed to update user', 'error'),
  });

  const columnsWithActions = [
    ...userColumns,
    {
      key: 'id',
      label: 'Action',
      render: (_val: string, row: AdminUser) => (
        <button
          type="button"
          onClick={() => toggleStatusMutation.mutate(row)}
          disabled={row.email === _user?.email}
          style={{
            padding: '4px 10px',
            borderRadius: 'var(--radius-sm)',
            border: '1px solid var(--color-outline-variant)',
            background: 'transparent',
            color: 'var(--color-on-surface)',
            cursor: row.email === _user?.email ? 'not-allowed' : 'pointer',
            fontSize: '0.8rem',
            opacity: row.email === _user?.email ? 0.5 : 1,
          }}
        >
          {row.status === 'active' ? 'Disable' : 'Enable'}
        </button>
      ),
    },
  ];

  const { data: stats, isLoading: statsLoading } = useQuery({
    queryKey: ['admin-stats'],
    queryFn: () => adminApi.getStats(),
    staleTime: 30_000,
  });
  const { data: users = [], isLoading: usersLoading } = useQuery({
    queryKey: ['admin-users'],
    queryFn: () => adminApi.listUsers(),
    staleTime: 30_000,
  });
  const loading = statsLoading || usersLoading;

  const tabs = [
    { key: 'overview', label: 'Overview' },
    { key: 'users', label: 'Users' },
  ];

  const statTiles = stats ? [
    { icon: 'Users', value: String(stats.total_users), label: 'Total Users', accent: 'primary', trend: '' },
    { icon: 'Library', value: String(stats.total_courses), label: 'Total Courses', accent: 'tertiary', trend: '' },
    { icon: 'FileText', value: String(stats.total_documents), label: 'Docs Processed', accent: 'secondary', trend: '' },
    { icon: 'MessagesSquare', value: String(stats.total_conversations), label: 'AI Conversations', accent: 'primary-container', trend: '' },
  ] : [];

  return (
    <AppShell
      navRole="admin"
      activeNavKey="dashboard"
      topBarVariant="tabs"
      tabs={tabs}
      activeTab={activeTab}
      onTabChange={setActiveTab}
      user={user ?? undefined}
    >
      <div className={styles.container}>
        <header className={styles.header}>
          <h1 className={styles.pageTitle}>Admin Dashboard</h1>
          <p className={styles.pageSubtitle}>Platform health, user management, and analytics overview.</p>
        </header>

        {activeTab === 'overview' && (
          <>
            <section className={styles.statsRow}>
              {loading ? (
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(200px, 1fr))', gap: 'var(--space-4)' }}>
                  {[1,2,3,4].map(i => <div key={i} style={{ height: 100, borderRadius: 'var(--radius-md)', background: 'var(--color-surface-container)', animation: 'pulse 1.5s infinite' }} />)}
                </div>
              ) : (
                statTiles.map((s, i) => (
                  <StatTile key={i} iconName={s.icon} value={s.value} label={s.label} trend={s.trend} accent={s.accent} />
                ))
              )}
            </section>

            {!loading && (
              <section className={styles.usersSection}>
                <h2 className={styles.sectionTitle}>All Users</h2>
                <DataTable
                  columns={userColumns}
                  data={users}
                  onViewAll={() => setActiveTab('users')}
                  viewAllLabel="View All Users"
                />
              </section>
            )}
          </>
        )}

        {activeTab === 'users' && (
          <section className={styles.usersSection}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 'var(--space-3)' }}>
              <h2 className={styles.sectionTitle} style={{ margin: 0 }}>All Users</h2>
              <button
                type="button"
                onClick={() => setShowCreateModal(true)}
                style={{
                  padding: '8px 16px',
                  borderRadius: 'var(--radius-md)',
                  border: 'none',
                  background: 'var(--color-primary)',
                  color: 'var(--color-on-primary)',
                  cursor: 'pointer',
                  fontWeight: 500,
                }}
              >
                + Provision User
              </button>
            </div>
            <DataTable
              columns={columnsWithActions}
              data={users}
            />
          </section>
        )}
      </div>

      <Modal isOpen={showCreateModal} onClose={() => setShowCreateModal(false)} title="Provision New User">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            setCreateError('');
            createMutation.mutate();
          }}
          style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}
        >
          <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <span>Email</span>
            <input
              type="email"
              required
              value={newEmail}
              onChange={(e) => setNewEmail(e.target.value)}
              placeholder="user@university.edu"
              style={{ padding: '8px 12px', borderRadius: 'var(--radius-sm)', border: '1px solid var(--color-outline-variant)' }}
            />
          </label>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <span>Name (optional)</span>
            <input
              type="text"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="Full Name"
              style={{ padding: '8px 12px', borderRadius: 'var(--radius-sm)', border: '1px solid var(--color-outline-variant)' }}
            />
          </label>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <span>Role</span>
            <select
              value={newRole}
              onChange={(e) => setNewRole(e.target.value as 'student' | 'faculty' | 'admin')}
              style={{ padding: '8px 12px', borderRadius: 'var(--radius-sm)', border: '1px solid var(--color-outline-variant)' }}
            >
              <option value="student">Student</option>
              <option value="faculty">Faculty</option>
              <option value="admin">Admin</option>
            </select>
          </label>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <span>Initial Password (min 8 chars)</span>
            <input
              type="password"
              required
              minLength={8}
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              placeholder="••••••••"
              style={{ padding: '8px 12px', borderRadius: 'var(--radius-sm)', border: '1px solid var(--color-outline-variant)' }}
            />
          </label>
          {createError && <div style={{ color: 'var(--color-error)', fontSize: '0.85rem' }}>{createError}</div>}
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 'var(--space-2)', marginTop: 'var(--space-2)' }}>
            <button type="button" onClick={() => setShowCreateModal(false)} style={{ padding: '8px 14px', borderRadius: 'var(--radius-sm)', border: '1px solid var(--color-outline-variant)', background: 'transparent', cursor: 'pointer' }}>
              Cancel
            </button>
            <button type="submit" disabled={createMutation.isPending} style={{ padding: '8px 16px', borderRadius: 'var(--radius-sm)', border: 'none', background: 'var(--color-primary)', color: 'var(--color-on-primary)', cursor: 'pointer' }}>
              {createMutation.isPending ? 'Creating...' : 'Create User'}
            </button>
          </div>
        </form>
      </Modal>
    </AppShell>
  );
}
