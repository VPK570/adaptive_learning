"use client";

import React, { useMemo, useState } from 'react';
import { Search, Copy, RefreshCw } from 'lucide-react';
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
import { getErrorMessage } from '@/lib/errors';
import { useToast } from '@/app/components/ToastContext';
import { BulkEnrolModal, CourseStudentsModal } from './EnrolmentModals';
import AddCourseModal from '@/app/faculty/dashboard/AddCourseModal';
import styles from './Admin.module.css';

type Role = 'student' | 'faculty' | 'admin';
type TabKey = 'overview' | 'users' | 'courses';

const ROLE_LABEL: Record<Role, string> = { student: 'Student', faculty: 'Faculty', admin: 'Admin' };
const MIN_PASSWORD = 8;
const MAX_NAME = 100;
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

function generatePassword(length = 12): string {
  const chars = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789';
  const bytes = new Uint32Array(length);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, b => chars[b % chars.length]).join('');
}

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

function UserCell({ row }: { row: AdminUser }) {
  return (
    <div className={styles.userCell}>
      <AvatarOrInitials name={row.name} />
      <div className={styles.userInfo}>
        <span className={styles.userName}>{row.name}</span>
        <span className={styles.userEmail}>{row.email}</span>
      </div>
    </div>
  );
}

const baseUserColumns = [
  { key: 'name', label: 'User', render: (_val: string, row: AdminUser) => <UserCell row={row} /> },
  { key: 'role', label: 'Role', render: (val: string) => <Badge variant="role" color={val}>{val}</Badge> },
  {
    key: 'status', label: 'Status',
    render: (val: string) => (
      <span className={`${styles.statusDot} ${val === 'active' ? styles.active : styles.offline}`}>
        {val === 'active' ? 'Active' : 'Disabled'}
      </span>
    ),
  },
];

/* ---------------------------------------------------------------- modals */

function AssignCoursesModal({ user, courses, onClose }: { user: AdminUser; courses: Course[]; onClose: () => void }) {
  const [edited, setEdited] = useState<string[] | null>(null);
  const [filter, setFilter] = useState('');
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['admin-user-courses', user.id],
    queryFn: () => adminApi.getUserCourses(user.id),
  });
  const selected = edited ?? data?.course_codes ?? [];
  const saveMutation = useMutation({
    mutationFn: () => adminApi.setUserCourses(user.id, selected),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-user-courses', user.id] });
      queryClient.invalidateQueries({ queryKey: ['courses'] });
      showToast('Courses assigned', 'success');
      onClose();
    },
    onError: (err) => showToast(getErrorMessage(err, 'Failed to assign courses'), 'error'),
  });
  const toggle = (code: string) => {
    setEdited(selected.includes(code) ? selected.filter(c => c !== code) : [...selected, code]);
  };
  const q = filter.trim().toLowerCase();
  const visible = q
    ? courses.filter(c => c.course_code.toLowerCase().includes(q) || c.course_name.toLowerCase().includes(q))
    : courses;

  return (
    <Modal isOpen onClose={onClose} title={`Assign courses to ${user.name}`} busy={saveMutation.isPending}>
      <div className={styles.formStack}>
        {isLoading ? (
          <p className={styles.label} role="status">Loading courses...</p>
        ) : isError ? (
          <p className={styles.formError} role="alert">
            {getErrorMessage(error, 'Could not load this user’s courses.')}{' '}
            <button type="button" className={styles.linkBtn} onClick={() => refetch()}>Retry</button>
          </p>
        ) : courses.length === 0 ? (
          <p className={styles.label}>No courses exist yet.</p>
        ) : (
          <>
            {courses.length > 6 && (
              <div className={styles.searchBox}>
                <Search size={16} aria-hidden="true" />
                <input
                  type="search"
                  value={filter}
                  onChange={e => setFilter(e.target.value)}
                  placeholder="Filter courses"
                  aria-label="Filter courses"
                />
              </div>
            )}
            <p className={styles.label} aria-live="polite">{selected.length} of {courses.length} selected</p>
            <div className={styles.courseList}>
              {visible.map(c => {
                // Students can join a course only once a faculty owns it; existing enrolments stay removable.
                const blocked = !c.owner_email && !selected.includes(c.course_code);
                return (
                  <label key={c.course_code} className={styles.courseOption} title={blocked ? 'Assign a faculty owner first' : undefined}>
                    <input
                      type="checkbox"
                      checked={selected.includes(c.course_code)}
                      onChange={() => toggle(c.course_code)}
                      disabled={blocked}
                    />
                    <span className={styles.courseOptionName}>{c.course_name}</span>
                    <span className={styles.userEmail}>
                      {c.course_code}{!c.owner_email && ' · No faculty yet'}
                    </span>
                  </label>
                );
              })}
              {visible.length === 0 && <p className={styles.label}>No courses match “{filter}”.</p>}
            </div>
          </>
        )}
        <div className={styles.modalActions}>
          <button type="button" onClick={onClose} className={styles.btnSecondary} disabled={saveMutation.isPending}>Cancel</button>
          <button
            type="button"
            onClick={() => saveMutation.mutate()}
            disabled={isLoading || isError || saveMutation.isPending}
            className={styles.btnPrimary}
          >
            {saveMutation.isPending ? 'Saving...' : 'Save'}
          </button>
        </div>
      </div>
    </Modal>
  );
}

function ConfirmModal({ title, message, confirmLabel, danger = false, pending, error, onConfirm, onClose }: {
  title: string;
  message: React.ReactNode;
  confirmLabel: string;
  danger?: boolean;
  pending: boolean;
  error?: string;
  onConfirm: () => void;
  onClose: () => void;
}) {
  return (
    <Modal isOpen onClose={onClose} title={title} busy={pending}>
      <div className={styles.formStack}>
        <p className={styles.confirmText}>{message}</p>
        {error && <div className={styles.formError} role="alert">{error}</div>}
        <div className={styles.modalActions}>
          <button type="button" onClick={onClose} className={styles.btnSecondary} disabled={pending}>Cancel</button>
          <button
            type="button"
            onClick={onConfirm}
            disabled={pending}
            className={danger ? styles.btnDanger : styles.btnPrimary}
          >
            {pending ? 'Working...' : confirmLabel}
          </button>
        </div>
      </div>
    </Modal>
  );
}

function ChangeRoleModal({ user, onClose }: { user: AdminUser; onClose: () => void }) {
  const [role, setRole] = useState<Role>((user.role as Role) || 'student');
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const mutation = useMutation({
    mutationFn: () => adminApi.updateUser(user.id, { role }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-users'] });
      showToast(`${user.name} is now ${ROLE_LABEL[role].toLowerCase()}`, 'success');
      onClose();
    },
  });
  const unchanged = role === user.role;
  return (
    <Modal isOpen onClose={onClose} title={`Change role for ${user.name}`} busy={mutation.isPending}>
      <form
        className={styles.formStack}
        onSubmit={e => { e.preventDefault(); if (!unchanged) mutation.mutate(); }}
      >
        <div className={styles.field}>
          <label className={styles.label} htmlFor="change-role">Role</label>
          <select id="change-role" value={role} onChange={e => setRole(e.target.value as Role)}>
            <option value="student">Student</option>
            <option value="faculty">Faculty</option>
            <option value="admin">Admin</option>
          </select>
        </div>
        {user.role === 'faculty' && role !== 'faculty' && (
          <p className={styles.hint}>Courses this person owns stay assigned to them until you pick a new owner on the Courses tab.</p>
        )}
        {role === 'admin' && !unchanged && (
          <p className={styles.hint}>Admins can manage every user and course.</p>
        )}
        {mutation.isError && (
          <div className={styles.formError} role="alert">{getErrorMessage(mutation.error, 'Failed to change role')}</div>
        )}
        <div className={styles.modalActions}>
          <button type="button" onClick={onClose} className={styles.btnSecondary} disabled={mutation.isPending}>Cancel</button>
          <button type="submit" disabled={unchanged || mutation.isPending} className={styles.btnPrimary}>
            {mutation.isPending ? 'Saving...' : 'Change role'}
          </button>
        </div>
      </form>
    </Modal>
  );
}

function ResetPasswordModal({ user, onClose }: { user: AdminUser; onClose: () => void }) {
  const [password, setPassword] = useState(() => generatePassword());
  const [touched, setTouched] = useState(false);
  const [done, setDone] = useState(false);
  const { showToast } = useToast();
  const mutation = useMutation({
    mutationFn: () => adminApi.updateUser(user.id, { password }),
    onSuccess: () => setDone(true),
  });
  const tooShort = password.length < MIN_PASSWORD;

  const copy = async () => {
    const ok = await copyText(password);
    showToast(ok ? 'Password copied' : 'Could not copy. Select the password and copy it manually.', ok ? 'success' : 'error');
  };

  return (
    <Modal isOpen onClose={onClose} title={`Reset password for ${user.name}`} busy={mutation.isPending}>
      {done ? (
        <div className={styles.formStack}>
          <p className={styles.confirmText}>
            The password was changed. Share this temporary password with {user.name} through a private channel. It won&apos;t be shown again.
          </p>
          <div className={styles.passwordRow}>
            <code className={styles.passwordValue}>{password}</code>
            <button type="button" className={styles.actionBtn} onClick={copy}>
              <Copy size={14} aria-hidden="true" /> Copy
            </button>
          </div>
          <div className={styles.modalActions}>
            <button type="button" onClick={onClose} className={styles.btnPrimary}>Done</button>
          </div>
        </div>
      ) : (
        <form
          className={styles.formStack}
          onSubmit={e => { e.preventDefault(); setTouched(true); if (!tooShort) mutation.mutate(); }}
        >
          <p className={styles.confirmText}>
            Set a new password for <strong>{user.email}</strong>. Their current password stops working right away.
          </p>
          <div className={styles.passwordField}>
            <FormField
              label="New password"
              type="text"
              name="new-password"
              autoComplete="new-password"
              value={password}
              minLength={MIN_PASSWORD}
              onChange={e => { setPassword(e.target.value); setTouched(true); }}
              error={touched && tooShort ? `Use at least ${MIN_PASSWORD} characters.` : undefined}
              hint="A random password is filled in. You can type your own."
            />
            <button
              type="button"
              className={styles.actionBtn}
              onClick={() => { setPassword(generatePassword()); setTouched(false); }}
            >
              <RefreshCw size={14} aria-hidden="true" /> Generate
            </button>
          </div>
          {mutation.isError && (
            <div className={styles.formError} role="alert">{getErrorMessage(mutation.error, 'Failed to reset password')}</div>
          )}
          <div className={styles.modalActions}>
            <button type="button" onClick={onClose} className={styles.btnSecondary} disabled={mutation.isPending}>Cancel</button>
            <button type="submit" disabled={mutation.isPending} className={styles.btnPrimary}>
              {mutation.isPending ? 'Saving...' : 'Reset password'}
            </button>
          </div>
        </form>
      )}
    </Modal>
  );
}

function CreateUserModal({ isOpen, onClose }: { isOpen: boolean; onClose: () => void }) {
  const [email, setEmail] = useState('');
  const [name, setName] = useState('');
  const [role, setRole] = useState<Role>('student');
  const [password, setPassword] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const queryClient = useQueryClient();
  const { showToast } = useToast();

  const emailError = !email.trim() ? 'Email is required.' : !EMAIL_RE.test(email.trim()) ? 'Enter a valid email address, like name@university.edu.' : '';
  const passwordError = password.length < MIN_PASSWORD ? `Use at least ${MIN_PASSWORD} characters.` : '';

  const reset = () => {
    setEmail(''); setName(''); setRole('student'); setPassword(''); setSubmitted(false);
  };

  const mutation = useMutation({
    mutationFn: () => adminApi.createUser({
      email: email.trim(),
      password,
      role,
      name: name.trim() || undefined,
    }),
    onSuccess: (created) => {
      queryClient.invalidateQueries({ queryKey: ['admin-users'] });
      queryClient.invalidateQueries({ queryKey: ['admin-stats'] });
      showToast(`Added ${created?.name || email.trim()}`, 'success');
      reset();
      mutation.reset();
      onClose();
    },
  });

  const close = () => {
    if (mutation.isPending) return;
    reset();
    mutation.reset();
    onClose();
  };

  return (
    <Modal isOpen={isOpen} onClose={close} title="Add user" busy={mutation.isPending}>
      <form
        noValidate
        onSubmit={(e) => {
          e.preventDefault();
          setSubmitted(true);
          if (emailError || passwordError || mutation.isPending) return;
          mutation.mutate();
        }}
        className={styles.formStack}
      >
        <FormField
          type="email"
          required
          label="Email"
          name="email"
          autoComplete="off"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          placeholder="user@university.edu"
          maxLength={254}
          error={submitted ? emailError || undefined : undefined}
        />
        <FormField
          label="Name (optional)"
          name="name"
          autoComplete="off"
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="Full name"
          maxLength={MAX_NAME}
        />
        <div className={styles.field}>
          <label className={styles.label} htmlFor="new-role">Role</label>
          <select id="new-role" value={role} onChange={(e) => setRole(e.target.value as Role)}>
            <option value="student">Student</option>
            <option value="faculty">Faculty</option>
            <option value="admin">Admin</option>
          </select>
        </div>
        <div className={styles.passwordField}>
          <FormField
            type="text"
            required
            label="Initial password"
            name="initial-password"
            autoComplete="new-password"
            value={password}
            minLength={MIN_PASSWORD}
            onChange={(e) => setPassword(e.target.value)}
            hint={`At least ${MIN_PASSWORD} characters. Share it with the user privately.`}
            error={(submitted || password.length > 0) && passwordError ? passwordError : undefined}
          />
          <button type="button" className={styles.actionBtn} onClick={() => setPassword(generatePassword())}>
            <RefreshCw size={14} aria-hidden="true" /> Generate
          </button>
        </div>
        {mutation.isError && (
          <div className={styles.formError} role="alert">{getErrorMessage(mutation.error, 'Failed to create user')}</div>
        )}
        <div className={styles.modalActions}>
          <button type="button" onClick={close} className={styles.btnSecondary} disabled={mutation.isPending}>
            Cancel
          </button>
          <button type="submit" disabled={mutation.isPending} className={styles.btnPrimary}>
            {mutation.isPending ? 'Adding...' : 'Add user'}
          </button>
        </div>
      </form>
    </Modal>
  );
}

/* ---------------------------------------------------------------- page */

const TABS: { key: TabKey; label: string; title: string; subtitle: string }[] = [
  { key: 'overview', label: 'Overview', title: 'Admin dashboard', subtitle: 'Platform health and recent sign-ups.' },
  { key: 'users', label: 'Users', title: 'Users', subtitle: 'Add people, change roles, reset passwords and control access.' },
  { key: 'courses', label: 'Courses', title: 'Courses', subtitle: 'Every course on the platform, its faculty owner and its enrolled students.' },
];

type PendingStatus = { user: AdminUser };
type PendingOwner = { course: Course; ownerEmail: string };

export default function AdminDashboard() {
  const me = useAuthStore(s => s.user);
  const [activeTab, setActiveTab] = useState<TabKey>('overview');
  const [showCreateModal, setShowCreateModal] = useState(false);
  const [assignUser, setAssignUser] = useState<AdminUser | null>(null);
  const [roleUser, setRoleUser] = useState<AdminUser | null>(null);
  const [passwordUser, setPasswordUser] = useState<AdminUser | null>(null);
  const [statusConfirm, setStatusConfirm] = useState<PendingStatus | null>(null);
  const [ownerConfirm, setOwnerConfirm] = useState<PendingOwner | null>(null);
  const [deleteUser, setDeleteUser] = useState<AdminUser | null>(null);
  const [showAddCourse, setShowAddCourse] = useState(false);
  const [userQuery, setUserQuery] = useState('');
  const [roleFilter, setRoleFilter] = useState<'all' | Role>('all');
  const [userSort, setUserSort] = useState<'newest' | 'name'>('newest');
  const [courseQuery, setCourseQuery] = useState('');
  // undefined: closed; '': open with no course picked
  const [bulkCourse, setBulkCourse] = useState<string | undefined>(undefined);
  const [studentsCourse, setStudentsCourse] = useState<Course | null>(null);
  const queryClient = useQueryClient();
  const { showToast } = useToast();

  const { data: stats, isLoading: statsLoading, isError: statsError, refetch: refetchStats } = useQuery({
    queryKey: ['admin-stats'],
    queryFn: () => adminApi.getStats(),
    staleTime: 30_000,
  });
  const usersQuery = useQuery({
    queryKey: ['admin-users'],
    queryFn: () => adminApi.listUsers(),
    staleTime: 30_000,
  });
  const coursesQuery = useQuery({
    queryKey: ['courses'],
    queryFn: ({ signal }) => coursesApi.list(signal),
    staleTime: 30_000,
  });
  const users = useMemo(() => usersQuery.data ?? [], [usersQuery.data]);
  const courses = useMemo(() => coursesQuery.data ?? [], [coursesQuery.data]);

  const statusMutation = useMutation({
    mutationFn: (row: AdminUser) => adminApi.updateUser(row.id, { is_active: row.status !== 'active' }),
    onSuccess: (_data, row) => {
      queryClient.invalidateQueries({ queryKey: ['admin-users'] });
      showToast(`${row.name} ${row.status === 'active' ? 'disabled' : 'enabled'}`, 'success');
      setStatusConfirm(null);
    },
  });

  const ownerMutation = useMutation({
    mutationFn: async ({ course, ownerEmail }: PendingOwner): Promise<void> => {
      if (ownerEmail) await coursesApi.update(course.course_code, { owner_email: ownerEmail });
      else await adminApi.unassignCourseOwner(course.course_code);
    },
    onSuccess: (_data, { course, ownerEmail }) => {
      queryClient.invalidateQueries({ queryKey: ['courses'] });
      showToast(ownerEmail ? `${course.course_code} owner updated` : `${course.course_code} is now unassigned`, 'success');
      setOwnerConfirm(null);
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (row: AdminUser) => adminApi.deleteUser(row.id),
    onSuccess: (data, row) => {
      queryClient.setQueryData<AdminUser[]>(['admin-users'], old => old?.filter(u => u.id !== row.id));
      queryClient.invalidateQueries({ queryKey: ['admin-users'] });
      queryClient.invalidateQueries({ queryKey: ['admin-stats'] });
      const n = data.unassigned_courses?.length ?? 0;
      if (n) queryClient.invalidateQueries({ queryKey: ['courses'] });
      showToast(
        n ? `${row.name} deleted. ${data.unassigned_courses.join(', ')} ${n === 1 ? 'is' : 'are'} now unassigned.` : `${row.name} deleted`,
        'success',
      );
      setDeleteUser(null);
    },
  });

  const adminCount = users.filter(u => u.role === 'admin').length;

  const isSelf = (row: AdminUser) => !!me && row.email?.toLowerCase() === me.email?.toLowerCase();
  const rowBusy = (row: AdminUser) => statusMutation.isPending && statusMutation.variables?.id === row.id;

  const userColumnsWithActions = [
    ...baseUserColumns,
    {
      key: 'id',
      label: 'Actions',
      render: (_val: string, row: AdminUser) => {
        const self = isSelf(row);
        const busy = rowBusy(row);
        return (
          <div className={styles.rowActions}>
            {row.role === 'student' && (
              <button type="button" onClick={() => setAssignUser(row)} className={styles.actionBtn} disabled={busy}>
                Assign courses
              </button>
            )}
            <button
              type="button"
              onClick={() => setRoleUser(row)}
              className={styles.actionBtn}
              disabled={self || busy}
              title={self ? 'You can’t change your own role' : undefined}
            >
              Change role
            </button>
            <button type="button" onClick={() => setPasswordUser(row)} className={styles.actionBtn} disabled={busy}>
              Reset password
            </button>
            <button
              type="button"
              onClick={() => { statusMutation.reset(); setStatusConfirm({ user: row }); }}
              disabled={self || busy}
              title={self ? 'You can’t disable your own account' : undefined}
              className={`${styles.actionBtn} ${row.status === 'active' ? styles.actionDanger : ''}`}
            >
              {busy ? 'Saving...' : row.status === 'active' ? 'Disable' : 'Enable'}
            </button>
            <button
              type="button"
              onClick={() => { deleteMutation.reset(); setDeleteUser(row); }}
              disabled={self || busy || (row.role === 'admin' && adminCount <= 1)}
              title={self ? 'You can’t delete your own account' : row.role === 'admin' && adminCount <= 1 ? 'You can’t delete the last admin' : undefined}
              className={`${styles.actionBtn} ${styles.actionDanger}`}
            >
              Delete
            </button>
          </div>
        );
      },
    },
  ];

  const facultyUsers = useMemo(
    () => users.filter(u => u.role === 'faculty').sort((a, b) => a.name.localeCompare(b.name)),
    [users],
  );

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
      render: (_val: string | null | undefined, row: Course) => {
        const saving = ownerMutation.isPending && ownerMutation.variables?.course.course_code === row.course_code;
        const current = row.owner_email || '';
        const ownerKnown = !current || facultyUsers.some(f => f.email === current);
        return (
          <select
            aria-label={`Owner of ${row.course_code}`}
            className={styles.ownerSelect}
            value={current}
            disabled={saving || usersQuery.isLoading}
            onChange={(e) => {
              if (e.target.value === current) return;
              ownerMutation.reset();
              setOwnerConfirm({ course: row, ownerEmail: e.target.value });
            }}
          >
            <option value="">Unassigned</option>
            {!ownerKnown && <option value={current}>{current}</option>}
            {facultyUsers.map(f => (
              <option key={f.id} value={f.email} title={f.email}>{f.name} ({f.email})</option>
            ))}
          </select>
        );
      },
    },
    {
      key: 'course_code',
      label: 'Students',
      render: (_val: string, row: Course) => (
        <div className={styles.rowActions}>
          <button type="button" className={styles.actionBtn} onClick={() => setStudentsCourse(row)}>
            View students
          </button>
          <button
            type="button"
            className={styles.actionBtn}
            onClick={() => setBulkCourse(row.course_code)}
            disabled={!row.owner_email}
            title={row.owner_email ? undefined : 'Assign a faculty owner first'}
          >
            Bulk enrol
          </button>
        </div>
      ),
    },
  ];

  const filteredUsers = useMemo(() => {
    const q = userQuery.trim().toLowerCase();
    const list = users.filter(u =>
      (roleFilter === 'all' || u.role === roleFilter) &&
      (!q || u.name?.toLowerCase().includes(q) || u.email?.toLowerCase().includes(q)),
    );
    if (userSort === 'name') return [...list].sort((a, b) => (a.name || '').localeCompare(b.name || ''));
    return [...list].sort((a, b) => (b.created_at || '').localeCompare(a.created_at || ''));
  }, [users, userQuery, roleFilter, userSort]);

  const filteredCourses = useMemo(() => {
    const q = courseQuery.trim().toLowerCase();
    return courses
      .filter(c => !q || c.course_code.toLowerCase().includes(q) || c.course_name.toLowerCase().includes(q) || (c.owner_email || '').toLowerCase().includes(q))
      .sort((a, b) => a.course_code.localeCompare(b.course_code));
  }, [courses, courseQuery]);

  const recentUsers = useMemo(
    () => [...users].sort((a, b) => (b.created_at || '').localeCompare(a.created_at || '')).slice(0, 5),
    [users],
  );

  const statTiles = stats ? [
    { icon: 'Users', value: String(stats.total_users), label: 'Total Users', accent: 'primary' },
    { icon: 'Library', value: String(stats.total_courses), label: 'Total Courses', accent: 'tertiary' },
    { icon: 'FileText', value: String(stats.total_documents), label: 'Docs Processed', accent: 'secondary' },
    { icon: 'MessagesSquare', value: String(stats.total_conversations), label: 'AI Conversations', accent: 'primary-container' },
  ] : [];

  const tab = TABS.find(t => t.key === activeTab) ?? TABS[0];
  const usersError = usersQuery.isError ? getErrorMessage(usersQuery.error, 'Could not load users.') : undefined;
  const coursesError = coursesQuery.isError ? getErrorMessage(coursesQuery.error, 'Could not load courses.') : undefined;

  const onTabKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
    e.preventDefault();
    const idx = TABS.findIndex(t => t.key === activeTab);
    const next = TABS[(idx + (e.key === 'ArrowRight' ? 1 : TABS.length - 1)) % TABS.length];
    setActiveTab(next.key);
    document.getElementById(`admin-tab-${next.key}`)?.focus();
  };

  const statusTarget = statusConfirm?.user;
  const ownerTargetName = ownerConfirm?.ownerEmail
    ? (facultyUsers.find(f => f.email === ownerConfirm.ownerEmail)?.name || ownerConfirm.ownerEmail)
    : '';

  return (
    <AppShell navRole="admin" activeNavKey="dashboard">
      <div className={styles.container}>
        <header className={styles.header}>
          <h1 className={styles.pageTitle}>{tab.title}</h1>
          <p className={styles.pageSubtitle}>{tab.subtitle}</p>
        </header>

        <div className={styles.tabList} role="tablist" aria-label="Admin sections" onKeyDown={onTabKeyDown}>
          {TABS.map(t => (
            <button
              key={t.key}
              id={`admin-tab-${t.key}`}
              type="button"
              role="tab"
              aria-selected={activeTab === t.key}
              aria-controls={`admin-panel-${t.key}`}
              tabIndex={activeTab === t.key ? 0 : -1}
              className={`${styles.tabBtn} ${activeTab === t.key ? styles.tabActive : ''}`}
              onClick={() => setActiveTab(t.key)}
            >
              {t.label}
            </button>
          ))}
        </div>

        {activeTab === 'overview' && (
          <div id="admin-panel-overview" role="tabpanel" aria-labelledby="admin-tab-overview" className={styles.panel}>
            <section className={styles.statsRow} aria-busy={statsLoading || undefined}>
              {statsLoading ? (
                [1, 2, 3, 4].map(i => <div key={i} className={styles.skeletonTile} aria-hidden="true" />)
              ) : statsError ? (
                <p className={`${styles.formError} ${styles.fullRow}`} role="alert">
                  Could not load platform stats.{' '}
                  <button type="button" className={styles.linkBtn} onClick={() => refetchStats()}>Retry</button>
                </p>
              ) : (
                statTiles.map(s => (
                  <StatTile key={s.label} iconName={s.icon} value={s.value} label={s.label} trend="" accent={s.accent} />
                ))
              )}
            </section>

            <section className={styles.usersSection}>
              <h2 className={styles.sectionTitle}>Recent sign-ups</h2>
              <DataTable
                ariaLabel="Recent sign-ups"
                columns={baseUserColumns}
                data={recentUsers}
                rowKey={(u: AdminUser) => u.id}
                isLoading={usersQuery.isLoading}
                error={usersError}
                onRetry={() => usersQuery.refetch()}
                emptyMessage="No users yet."
                skeletonRows={3}
                onViewAll={users.length > 0 ? () => setActiveTab('users') : undefined}
                viewAllLabel={`View all ${users.length} users`}
              />
            </section>
          </div>
        )}

        {activeTab === 'users' && (
          <section id="admin-panel-users" role="tabpanel" aria-labelledby="admin-tab-users" className={styles.usersSection}>
            <div className={styles.toolbar}>
              <div className={styles.searchBox}>
                <Search size={16} aria-hidden="true" />
                <input
                  type="search"
                  value={userQuery}
                  onChange={e => setUserQuery(e.target.value)}
                  placeholder="Search by name or email"
                  aria-label="Search users"
                />
              </div>
              <select
                className={styles.toolbarSelect}
                aria-label="Filter by role"
                value={roleFilter}
                onChange={e => setRoleFilter(e.target.value as 'all' | Role)}
              >
                <option value="all">All roles</option>
                <option value="student">Students</option>
                <option value="faculty">Faculty</option>
                <option value="admin">Admins</option>
              </select>
              <select
                className={styles.toolbarSelect}
                aria-label="Sort users"
                value={userSort}
                onChange={e => setUserSort(e.target.value as 'newest' | 'name')}
              >
                <option value="newest">Newest first</option>
                <option value="name">Name A–Z</option>
              </select>
              <button type="button" onClick={() => setShowCreateModal(true)} className={`${styles.btnPrimary} ${styles.toolbarAction}`}>
                + Add user
              </button>
            </div>
            {!usersQuery.isLoading && !usersQuery.isError && (
              <p className={styles.resultCount} aria-live="polite">
                {filteredUsers.length === users.length
                  ? `${users.length} user${users.length === 1 ? '' : 's'}`
                  : `${filteredUsers.length} of ${users.length} users`}
              </p>
            )}
            <DataTable
              ariaLabel="Users"
              columns={userColumnsWithActions}
              data={filteredUsers}
              rowKey={(u: AdminUser) => u.id}
              isLoading={usersQuery.isLoading}
              error={usersError}
              onRetry={() => usersQuery.refetch()}
              emptyMessage={users.length === 0 ? 'No users yet. Add the first one.' : 'No users match your filters.'}
            />
          </section>
        )}

        {activeTab === 'courses' && (
          <section id="admin-panel-courses" role="tabpanel" aria-labelledby="admin-tab-courses" className={styles.usersSection}>
            <div className={styles.toolbar}>
              <div className={styles.searchBox}>
                <Search size={16} aria-hidden="true" />
                <input
                  type="search"
                  value={courseQuery}
                  onChange={e => setCourseQuery(e.target.value)}
                  placeholder="Search by code, name or owner"
                  aria-label="Search courses"
                />
              </div>
              <button
                type="button"
                onClick={() => setBulkCourse('')}
                className={`${styles.btnSecondary} ${styles.toolbarAction}`}
                disabled={!courses.some(c => c.owner_email)}
              >
                + Bulk enrol
              </button>
              <button type="button" onClick={() => setShowAddCourse(true)} className={`${styles.btnPrimary} ${styles.toolbarAction}`}>
                + Add course
              </button>
            </div>
            {!coursesQuery.isLoading && !coursesQuery.isError && (
              <p className={styles.resultCount} aria-live="polite">
                {filteredCourses.length === courses.length
                  ? `${courses.length} course${courses.length === 1 ? '' : 's'}`
                  : `${filteredCourses.length} of ${courses.length} courses`}
              </p>
            )}
            <DataTable
              ariaLabel="Courses"
              columns={courseColumns}
              data={filteredCourses}
              rowKey={(c: Course) => c.course_code}
              isLoading={coursesQuery.isLoading}
              error={coursesError}
              onRetry={() => coursesQuery.refetch()}
              emptyMessage={courses.length === 0 ? 'No courses yet. Add one, or faculty can create courses from their dashboard.' : 'No courses match your search.'}
            />
          </section>
        )}
      </div>

      {assignUser && (
        <AssignCoursesModal user={assignUser} courses={courses} onClose={() => setAssignUser(null)} />
      )}
      {bulkCourse !== undefined && (
        <BulkEnrolModal courses={courses} initialCourse={bulkCourse} onClose={() => setBulkCourse(undefined)} />
      )}
      {studentsCourse && (
        <CourseStudentsModal
          course={studentsCourse}
          onClose={() => setStudentsCourse(null)}
          onAddStudents={() => { setBulkCourse(studentsCourse.course_code); setStudentsCourse(null); }}
        />
      )}
      {roleUser && <ChangeRoleModal user={roleUser} onClose={() => setRoleUser(null)} />}
      {passwordUser && <ResetPasswordModal user={passwordUser} onClose={() => setPasswordUser(null)} />}

      {statusTarget && (
        <ConfirmModal
          title={statusTarget.status === 'active' ? `Disable ${statusTarget.name}?` : `Enable ${statusTarget.name}?`}
          message={statusTarget.status === 'active'
            ? `${statusTarget.email} won't be able to sign in until you enable the account again.`
            : `${statusTarget.email} will be able to sign in again.`}
          confirmLabel={statusTarget.status === 'active' ? 'Disable' : 'Enable'}
          danger={statusTarget.status === 'active'}
          pending={statusMutation.isPending}
          error={statusMutation.isError ? getErrorMessage(statusMutation.error, 'Failed to update user') : undefined}
          onConfirm={() => statusMutation.mutate(statusTarget)}
          onClose={() => setStatusConfirm(null)}
        />
      )}

      {ownerConfirm && (
        <ConfirmModal
          title={ownerConfirm.ownerEmail ? `Transfer ${ownerConfirm.course.course_code}?` : `Unassign ${ownerConfirm.course.course_code}?`}
          message={ownerConfirm.ownerEmail
            ? `${ownerTargetName} will own “${ownerConfirm.course.course_name}” and manage its materials.${ownerConfirm.course.owner_email ? ` ${ownerConfirm.course.owner_email} will lose access.` : ''}`
            : `“${ownerConfirm.course.course_name}” will have no faculty owner. ${ownerConfirm.course.owner_email || 'The current owner'} will lose access; admins can still manage it.`}
          confirmLabel={ownerConfirm.ownerEmail ? 'Transfer' : 'Unassign'}
          danger={!ownerConfirm.ownerEmail}
          pending={ownerMutation.isPending}
          error={ownerMutation.isError ? getErrorMessage(ownerMutation.error, 'Failed to update course owner') : undefined}
          onConfirm={() => ownerMutation.mutate(ownerConfirm)}
          onClose={() => setOwnerConfirm(null)}
        />
      )}

      {deleteUser && (() => {
        const owned = courses.filter(c => c.owner_email && c.owner_email.toLowerCase() === deleteUser.email.toLowerCase());
        return (
          <ConfirmModal
            title={`Delete ${deleteUser.name}?`}
            message={
              <>
                {deleteUser.email} will be removed and can&apos;t sign in. Their course enrolments are removed too.
                {owned.length > 0 && (
                  <> {owned.length === 1 ? 'Their course' : 'Their courses'} {owned.map(c => c.course_code).join(', ')} will
                  be left unassigned until you pick a new owner.</>
                )}
                {' '}This can&apos;t be undone.
              </>
            }
            confirmLabel="Delete user"
            danger
            pending={deleteMutation.isPending}
            error={deleteMutation.isError ? getErrorMessage(deleteMutation.error, 'Failed to delete user') : undefined}
            onConfirm={() => deleteMutation.mutate(deleteUser)}
            onClose={() => setDeleteUser(null)}
          />
        );
      })()}

      <AddCourseModal
        isOpen={showAddCourse}
        onClose={() => setShowAddCourse(false)}
        onSuccess={() => {
          queryClient.invalidateQueries({ queryKey: ['courses'] });
          queryClient.invalidateQueries({ queryKey: ['admin-stats'] });
        }}
        owners={facultyUsers}
      />

      <CreateUserModal isOpen={showCreateModal} onClose={() => setShowCreateModal(false)} />
    </AppShell>
  );
}
