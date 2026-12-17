"use client";

import React, { useEffect, useState } from 'react';
import AppShell from '@/app/components/AppShell';
import StatTile from '@/app/components/StatTile';
import DataTable from '@/app/components/DataTable';
import Badge from '@/app/components/Badge';
import AvatarOrInitials from '@/app/components/AvatarOrInitials';
import Modal from '@/app/components/Modal';
import FormField from '@/app/components/FormField';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { adminApi, type AdminUser } from '@/lib/api/admin';
import { coursesApi } from '@/lib/api/courses';
import type { Course } from '@/lib/api/types';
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

function AssignCoursesModal({ user, courses, onClose }: { user: AdminUser; courses: Course[]; onClose: () => void }) {
  const [selected, setSelected] = useState<string[]>([]);
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const { data, isLoading } = useQuery({
    queryKey: ['admin-user-courses', user.id],
    queryFn: () => adminApi.getUserCourses(user.id),
  });
  useEffect(() => {
    if (data) setSelected(data.course_codes);
  }, [data]);
  const saveMutation = useMutation({
    mutationFn: () => adminApi.setUserCourses(user.id, selected),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-user-courses', user.id] });
      queryClient.invalidateQueries({ queryKey: ['courses'] });
      showToast('Courses assigned', 'success');
      onClose();
    },
    onError: () => showToast('Failed to assign courses', 'error'),
  });
  const toggle = (code: string) => {
    setSelected(prev => prev.includes(code) ? prev.filter(c => c !== code) : [...prev, code]);
  };
  return (
    <Modal isOpen onClose={onClose} title={`Assign Courses — ${user.name}`}>
      <div className={styles.formStack}>
        {isLoading ? (
          <p className={styles.label}>Loading courses...</p>
        ) : courses.length === 0 ? (
          <p className={styles.label}>No courses exist yet.</p>
        ) : (
          <div className={styles.courseList}>
            {courses.map(c => (
              <label key={c.course_code} className={styles.courseOption}>
                <input
                  type="checkbox"
                  checked={selected.includes(c.course_code)}
                  onChange={() => toggle(c.course_code)}
                />
                <span>{c.course_name}</span>
                <span className={styles.userEmail}>{c.course_code}</span>
              </label>
            ))}
          </div>
        )}
        <div className={styles.modalActions}>
          <button type="button" onClick={onClose} className={styles.btnSecondary}>Cancel</button>
          <button
            type="button"
            onClick={() => saveMutation.mutate()}
            disabled={isLoading || saveMutation.isPending}
            className={styles.btnPrimary}
          >
            {saveMutation.isPending ? 'Saving...' : 'Save'}
          </button>
        </div>
      </div>
    </Modal>
  );
}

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
  const [assignUser, setAssignUser] = useState<AdminUser | null>(null);
  const queryClient = useQueryClient();
  const { showToast } = useToast();

  const ownerMutation = useMutation({
    mutationFn: ({ code, owner }: { code: string; owner: string }) =>
      coursesApi.update(code, { owner_email: owner }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['courses'] });
      showToast('Course owner updated', 'success');
    },
    onError: () => showToast('Failed to update course owner', 'error'),
  });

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
        <div className={styles.rowActions}>
          {row.role === 'student' && (
            <button
              type="button"
              onClick={() => setAssignUser(row)}
              className={styles.actionBtn}
            >
              Assign Courses
            </button>
          )}
          <button
            type="button"
            onClick={() => toggleStatusMutation.mutate(row)}
            disabled={row.email === _user?.email}
            className={styles.actionBtn}
          >
            {row.status === 'active' ? 'Disable' : 'Enable'}
          </button>
        </div>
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
  const { data: courses = [] } = useQuery({
    queryKey: ['courses'],
    queryFn: ({ signal }) => coursesApi.list(signal),
    staleTime: 30_000,
  });
  const loading = statsLoading || usersLoading;

  const facultyUsers = users.filter(u => u.role === 'faculty');
  const courseColumns = [
    {
      key: 'course_name',
      label: 'Course',
      render: (val: string, row: Course) => (
        <div className={styles.userInfo}>
          <span className={styles.userName}>{val}</span>
          <span className={styles.userEmail}>{row.course_code}</span>
        </div>
      ),
    },
    {
      key: 'owner_email',
      label: 'Owner',
      render: (_val: string | null | undefined, row: Course) => (
        <select
          aria-label={`Owner for ${row.course_code}`}
          className={styles.ownerSelect}
          value={row.owner_email || ''}
          onChange={(e) => {
            if (e.target.value) ownerMutation.mutate({ code: row.course_code, owner: e.target.value });
          }}
        >
          <option value="" disabled>Unassigned</option>
          {facultyUsers.map(f => (
            <option key={f.id} value={f.email}>{f.name} ({f.email})</option>
          ))}
        </select>
      ),
    },
  ];

  const tabs = [
    { key: 'overview', label: 'Overview' },
    { key: 'users', label: 'Users' },
    { key: 'courses', label: 'Courses' },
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
                <div className={styles.skeletonGrid}>
                  {[1,2,3,4].map(i => <div key={i} className={styles.skeletonTile} />)}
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

        {activeTab === 'courses' && (
          <section className={styles.usersSection}>
            <h2 className={styles.sectionTitle}>All Courses</h2>
            <DataTable columns={courseColumns} data={courses} />
          </section>
        )}

        {activeTab === 'users' && (
          <section className={styles.usersSection}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 'var(--space-3)' }}>
              <h2 className={styles.sectionTitle} style={{ margin: 0 }}>All Users</h2>
              <button
                type="button"
                onClick={() => setShowCreateModal(true)}
                className={styles.btnPrimary}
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

      {assignUser && (
        <AssignCoursesModal
          user={assignUser}
          courses={courses}
          onClose={() => setAssignUser(null)}
        />
      )}

      <Modal isOpen={showCreateModal} onClose={() => setShowCreateModal(false)} title="Provision New User">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            setCreateError('');
            createMutation.mutate();
          }}
          className={styles.formStack}
        >
          <FormField
            type="email"
            required
            label="Email"
            value={newEmail}
            onChange={(e) => setNewEmail(e.target.value)}
            placeholder="user@university.edu"
          />
          <FormField
            label="Name (optional)"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            placeholder="Full Name"
          />
          <div className={styles.field}>
            <label className={styles.label} htmlFor="new-role">Role</label>
            <select
              id="new-role"
              value={newRole}
              onChange={(e) => setNewRole(e.target.value as 'student' | 'faculty' | 'admin')}
            >
              <option value="student">Student</option>
              <option value="faculty">Faculty</option>
              <option value="admin">Admin</option>
            </select>
          </div>
          <FormField
            type="password"
            required
            label="Initial Password (min 8 chars)"
            value={newPassword}
            onChange={(e) => setNewPassword(e.target.value)}
            placeholder="••••••••"
          />
          {createError && <div className={styles.formError}>{createError}</div>}
          <div className={styles.modalActions}>
            <button type="button" onClick={() => setShowCreateModal(false)} className={styles.btnSecondary}>
              Cancel
            </button>
            <button type="submit" disabled={createMutation.isPending} className={styles.btnPrimary}>
              {createMutation.isPending ? 'Creating...' : 'Create User'}
            </button>
          </div>
        </form>
      </Modal>
    </AppShell>
  );
}
