"use client";

import React, { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Copy, Plus, Search } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import AvatarOrInitials from '@/app/components/AvatarOrInitials';
import DataTable from '@/app/components/DataTable';
import DayChart from '@/app/components/DayChart';
import FormField from '@/app/components/FormField';
import Modal from '@/app/components/Modal';
import { useToast } from '@/app/components/ToastContext';
import { Button, Empty, Loading, Notice, PageHead, Tag } from '@/app/components/ui';
import { adminApi, type AdminUser } from '@/lib/api/admin';
import { coursesApi } from '@/lib/api/courses';
import type { Course } from '@/lib/api/types';
import { copyText } from '@/lib/copyText';
import { getErrorMessage } from '@/lib/errors';
import { useAuthStore } from '@/lib/store/authStore';
import AddCourseModal from '@/app/faculty/dashboard/AddCourseModal';
import EditCourseModal from '@/app/faculty/dashboard/EditCourseModal';
import { CourseIcon } from '@/app/components/CourseIcon';
import BulkImportModal from './BulkImportModal';
import { BulkEnrolModal, CourseStudentsModal } from './EnrolmentModals';
import LockoutsPanel from './LockoutsPanel';
import RowMenu from './RowMenu';
import styles from './Admin.module.css';

type Role = 'student' | 'faculty' | 'admin';
type TabKey = 'overview' | 'users' | 'courses' | 'lockouts';

const ROLE_LABEL: Record<Role, string> = { student: 'Student', faculty: 'Faculty', admin: 'Admin' };
const MIN_PASSWORD = 8;
const MAX_NAME = 100;
const PAGE_SIZE = 25;
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

function generatePassword(length = 12): string {
  const chars = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789';
  const bytes = new Uint32Array(length);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, b => chars[b % chars.length]).join('');
}

/** `value`, once it has stopped changing for `ms`. */
function useDebounced(value: string, ms = 300): string {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return settled;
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
  { key: 'name', label: 'Name', render: (_val: string, row: AdminUser) => <UserCell row={row} /> },
  { key: 'role', label: 'Role', render: (val: string) => ROLE_LABEL[val as Role] ?? val },
  {
    key: 'status', label: 'Status',
    render: (val: string) => (val === 'active' ? 'Active' : <Tag tone="bad">Disabled</Tag>),
  },
];

/* ---------------------------------------------------------------- modals */

function AssignCoursesModal({ user, courses, coursesLoading, coursesError, onRetryCourses, onClose }: {
  user: AdminUser;
  courses: Course[];
  coursesLoading: boolean;
  coursesError?: string;
  onRetryCourses: () => void;
  onClose: () => void;
}) {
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
      showToast('Courses saved', 'success');
      onClose();
    },
    onError: (err) => showToast(getErrorMessage(err, 'Couldn’t assign courses'), 'error'),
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
        {isLoading || coursesLoading ? (
          <Loading label="Loading courses" />
        ) : coursesError ? (
          <Notice onRetry={onRetryCourses}>{coursesError}</Notice>
        ) : isError ? (
          <Notice onRetry={() => refetch()}>{getErrorMessage(error, 'Couldn’t load this person’s courses.')}</Notice>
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
                      {c.course_code}{!c.owner_email && ' (no faculty yet)'}
                    </span>
                  </label>
                );
              })}
              {visible.length === 0 && <p className={styles.label}>No courses match “{filter}”.</p>}
            </div>
          </>
        )}
        <div className={styles.modalActions}>
          <Button onClick={onClose} disabled={saveMutation.isPending}>Cancel</Button>
          <Button
            variant="primary"
            onClick={() => saveMutation.mutate()}
            disabled={isLoading || isError || coursesLoading || !!coursesError || saveMutation.isPending}
            busy={saveMutation.isPending}
          >
            Save
          </Button>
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
        {error && <Notice>{error}</Notice>}
        <div className={styles.modalActions}>
          <Button onClick={onClose} disabled={pending}>Cancel</Button>
          <Button variant={danger ? 'danger' : 'primary'} onClick={onConfirm} busy={pending} disabled={pending}>{confirmLabel}</Button>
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
          <p className={styles.hint}>Courses this person owns stay assigned to them until you pick a new owner under Courses.</p>
        )}
        {role === 'admin' && !unchanged && (
          <p className={styles.hint}>Admins can manage every user and course.</p>
        )}
        {mutation.isError && (
          <Notice>{getErrorMessage(mutation.error, 'Couldn’t change role')}</Notice>
        )}
        <div className={styles.modalActions}>
          <Button onClick={onClose} disabled={mutation.isPending}>Cancel</Button>
          <Button type="submit" variant="primary" busy={mutation.isPending} disabled={unchanged || mutation.isPending}>Change role</Button>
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
    try {
      await copyText(password);
      showToast('Password copied', 'success');
    } catch {
      showToast('Couldn’t copy. Select the password and copy it yourself.', 'error');
    }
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
            <Button onClick={copy}><Copy size={16} aria-hidden="true" />Copy</Button>
          </div>
          <div className={styles.modalActions}>
            <Button variant="primary" onClick={onClose}>Done</Button>
          </div>
        </div>
      ) : (
        <form
          className={styles.formStack}
          onSubmit={e => { e.preventDefault(); setTouched(true); if (!tooShort) mutation.mutate(); }}
        >
          <p className={styles.confirmText}>
            Set a new password for <strong>{user.email}</strong>. Their current password stops working right away and they are signed out everywhere.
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
            <Button size="sm" onClick={() => { setPassword(generatePassword()); setTouched(false); }}>Make another</Button>
          </div>
          {mutation.isError && (
            <Notice>{getErrorMessage(mutation.error, 'Couldn’t reset password')}</Notice>
          )}
          <div className={styles.modalActions}>
            <Button onClick={onClose} disabled={mutation.isPending}>Cancel</Button>
            <Button type="submit" variant="primary" busy={mutation.isPending} disabled={mutation.isPending}>Reset password</Button>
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
    <Modal isOpen={isOpen} onClose={close} title="Add person" busy={mutation.isPending}>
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
          error={(submitted && emailError) || undefined}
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
          <Button size="sm" onClick={() => setPassword(generatePassword())}>Make one up</Button>
        </div>
        {mutation.isError && (
          <Notice>{getErrorMessage(mutation.error, 'Couldn’t create user')}</Notice>
        )}
        <div className={styles.modalActions}>
          <Button onClick={close} disabled={mutation.isPending}>Cancel</Button>
          <Button type="submit" variant="primary" busy={mutation.isPending} disabled={mutation.isPending}>Add person</Button>
        </div>
      </form>
    </Modal>
  );
}

/* ---------------------------------------------------------------- page */

const TABS: Record<TabKey, { title: string; lede: string }> = {
  overview: { title: 'Overview', lede: 'Who’s here and what they’re using.' },
  users: { title: 'People', lede: 'Add people, change roles, reset passwords and control access.' },
  courses: { title: 'Courses', lede: 'Every course, its faculty owner and its students.' },
  lockouts: { title: 'Lockouts', lede: 'Failed sign-ins on record, and who is locked out right now.' },
};

/** "A, B and 3 more" */
function listed(names: string[]): string {
  if (names.length > 3) return `${names.slice(0, 2).join(', ')} and ${names.length - 2} more`;
  return names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}` : names[0];
}

type PendingStatus = { user: AdminUser };
type PendingOwner = { course: Course; ownerEmail: string };

export default function AdminDashboard() {
  const me = useAuthStore(s => s.user);
  // The sidebar links here with ?tab=, so the section is whatever the URL says.
  const tabParam = useSearchParams().get('tab') ?? '';
  const activeTab: TabKey = Object.hasOwn(TABS, tabParam) ? (tabParam as TabKey) : 'overview';
  const [showCreateModal, setShowCreateModal] = useState(false);
  const [assignUser, setAssignUser] = useState<AdminUser | null>(null);
  const [roleUser, setRoleUser] = useState<AdminUser | null>(null);
  const [passwordUser, setPasswordUser] = useState<AdminUser | null>(null);
  const [statusConfirm, setStatusConfirm] = useState<PendingStatus | null>(null);
  const [ownerConfirm, setOwnerConfirm] = useState<PendingOwner | null>(null);
  const [signOutUser, setSignOutUser] = useState<AdminUser | null>(null);
  const [deleteUser, setDeleteUser] = useState<AdminUser | null>(null);
  const [showImport, setShowImport] = useState(false);
  const [showAddCourse, setShowAddCourse] = useState(false);
  // undefined: closed; '': open with no course picked
  const [enrolCourse, setEnrolCourse] = useState<string | undefined>(undefined);
  const [editCourse, setEditCourse] = useState<Course | null>(null);
  const [studentsCourse, setStudentsCourse] = useState<Course | null>(null);
  const [userQuery, setUserQuery] = useState('');
  const [roleFilter, setRoleFilter] = useState<'all' | Role>('all');
  const [statusFilter, setStatusFilter] = useState<'all' | 'active' | 'disabled'>('all');
  const [userSort, setUserSort] = useState<'newest' | 'name'>('newest');
  const [page, setPage] = useState(0);
  const [courseQuery, setCourseQuery] = useState('');
  const queryClient = useQueryClient();
  const { showToast } = useToast();

  const { data: stats, isLoading: statsLoading, isError: statsError, refetch: refetchStats } = useQuery({
    queryKey: ['admin-stats'],
    queryFn: () => adminApi.getStats(),
    staleTime: 30_000,
  });
  // Every user query starts with 'admin-users', so one invalidation refreshes all three.
  const recentQuery = useQuery({
    queryKey: ['admin-users', 'recent'],
    queryFn: ({ signal }) => adminApi.listUsers({ limit: 5 }, signal),
    staleTime: 30_000,
  });
  const facultyQuery = useQuery({
    queryKey: ['admin-users', 'faculty'],
    queryFn: ({ signal }) => adminApi.listUsers({ role: 'faculty', sort: 'name' }, signal),
    enabled: activeTab === 'courses',
    staleTime: 30_000,
  });
  const search = useDebounced(userQuery.trim());
  const userParams = {
    q: search || undefined,
    role: roleFilter === 'all' ? undefined : roleFilter,
    status: statusFilter === 'all' ? undefined : statusFilter,
    sort: userSort,
    limit: PAGE_SIZE,
    offset: page * PAGE_SIZE,
  };
  const usersQuery = useQuery({
    queryKey: ['admin-users', 'list', userParams],
    queryFn: ({ signal }) => adminApi.listUsers(userParams, signal),
    enabled: activeTab === 'users',
    placeholderData: keepPreviousData,
    staleTime: 30_000,
  });
  const coursesQuery = useQuery({
    queryKey: ['courses'],
    queryFn: ({ signal }) => coursesApi.list(signal),
    staleTime: 30_000,
  });
  const users = usersQuery.data?.users ?? [];
  const usersTotal = usersQuery.data?.total ?? 0;
  const pageCount = Math.max(1, Math.ceil(usersTotal / PAGE_SIZE));
  // The last page can empty out (e.g. a user disabled while filtering by Active): step back.
  if (usersQuery.data && !usersQuery.isPlaceholderData && page >= pageCount) setPage(pageCount - 1);
  const filtered = !!search || roleFilter !== 'all' || statusFilter !== 'all';
  const courses = useMemo(() => coursesQuery.data ?? [], [coursesQuery.data]);

  const statusMutation = useMutation({
    mutationFn: (row: AdminUser) => adminApi.updateUser(row.id, { is_active: row.status !== 'active' }),
    onSuccess: (_data, row) => {
      queryClient.invalidateQueries({ queryKey: ['admin-users'] });
      showToast(`${row.name} ${row.status === 'active' ? 'disabled' : 'enabled'}`, 'success');
      setStatusConfirm(null);
    },
  });

  const signOutMutation = useMutation({
    mutationFn: (row: AdminUser) => adminApi.signOutUser(row.id),
    onSuccess: (_data, row) => {
      showToast(`${row.name} was signed out everywhere`, 'success');
      setSignOutUser(null);
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (row: AdminUser) => adminApi.deleteUser(row.id),
    onSuccess: (data, row) => {
      const freed = data.unassigned_courses ?? [];
      queryClient.invalidateQueries({ queryKey: ['admin-users'] });
      queryClient.invalidateQueries({ queryKey: ['admin-stats'] });
      queryClient.invalidateQueries({ queryKey: ['courses'] });
      showToast(
        freed.length ? `${row.name} deleted. ${freed.join(', ')} ${freed.length === 1 ? 'has' : 'have'} no owner now.` : `${row.name} deleted`,
        'success',
      );
      setDeleteUser(null);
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

  const isSelf = (row: AdminUser) => !!me && row.email?.toLowerCase() === me.email?.toLowerCase();
  const rowBusy = (row: AdminUser) => statusMutation.isPending && statusMutation.variables?.id === row.id;

  const userColumnsWithActions = [
    ...baseUserColumns,
    {
      key: 'id',
      label: 'Actions',
      actions: true,
      render: (_val: string, row: AdminUser) => {
        const self = isSelf(row);
        const busy = rowBusy(row);
        return (
          <RowMenu
            label={`Actions for ${row.name}`}
            busy={busy}
            note={self ? 'This is you. Change your password on your profile; another admin can change the rest.' : undefined}
            items={self ? [] : [
              ...(row.role === 'student' ? [{ label: 'Assign courses', onSelect: () => setAssignUser(row) }] : []),
              { label: 'Change role', onSelect: () => setRoleUser(row) },
              { label: 'Reset password', onSelect: () => setPasswordUser(row) },
              { label: 'Sign out everywhere', onSelect: () => { signOutMutation.reset(); setSignOutUser(row); } },
              {
                label: row.status === 'active' ? 'Disable account' : 'Enable account',
                danger: row.status === 'active',
                onSelect: () => { statusMutation.reset(); setStatusConfirm({ user: row }); },
              },
              // The server refuses to delete the last admin.
              { label: 'Delete account', danger: true, onSelect: () => { deleteMutation.reset(); setDeleteUser(row); } },
            ]}
          />
        );
      },
    },
  ];

  const facultyUsers = facultyQuery.data?.users ?? [];

  const courseColumns = [
    {
      key: 'course_name',
      label: 'Course',
      render: (val: string, row: Course) => (
        <div className={styles.userInfo}>
          <span className={styles.userName}><CourseIcon icon={row.icon} className={styles.courseIcon} />{val}</span>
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
            disabled={saving || !facultyQuery.data}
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
      actions: true,
      render: (_val: string, row: Course) => (
        <div className={styles.rowActions}>
          <Button size="sm" variant="quiet" onClick={() => setEditCourse(row)} aria-label={`Edit ${row.course_code}`}>Edit</Button>
          <Button size="sm" onClick={() => setStudentsCourse(row)} aria-label={`Students in ${row.course_code}`}>Students</Button>
          <Button
            size="sm"
            variant="quiet"
            onClick={() => setEnrolCourse(row.course_code)}
            disabled={!row.owner_email}
            title={row.owner_email ? undefined : 'Assign a faculty owner first'}
            aria-label={`Enrol students in ${row.course_code}`}
          >
            Enrol
          </Button>
        </div>
      ),
    },
  ];

  const filteredCourses = useMemo(() => {
    const q = courseQuery.trim().toLowerCase();
    return courses
      .filter(c => !q || c.course_code.toLowerCase().includes(q) || c.course_name.toLowerCase().includes(q) || (c.owner_email || '').toLowerCase().includes(q))
      .sort((a, b) => a.course_code.localeCompare(b.course_code));
  }, [courses, courseQuery]);

  const tab = TABS[activeTab];
  // A failed background refresh keeps showing the rows we have; only a failed first load is an error.
  const usersError = usersQuery.isError && (!usersQuery.data || usersQuery.isPlaceholderData)
    ? getErrorMessage(usersQuery.error, 'Couldn’t load users.') : undefined;
  const recentError = recentQuery.isError && !recentQuery.data
    ? getErrorMessage(recentQuery.error, 'Couldn’t load users.') : undefined;
  const coursesError = coursesQuery.isError && !coursesQuery.data ? getErrorMessage(coursesQuery.error, 'Couldn’t load courses.') : undefined;

  const unowned = courses.filter(c => !c.owner_email);
  const statusTarget = statusConfirm?.user;
  const ownerTargetName = ownerConfirm?.ownerEmail
    ? (facultyUsers.find(f => f.email === ownerConfirm.ownerEmail)?.name || ownerConfirm.ownerEmail)
    : '';

  return (
    <AppShell role="admin" nav={activeTab}>
      <PageHead
        title={tab.title}
        actions={activeTab === 'courses' ? (
          <>
            <Button onClick={() => setEnrolCourse('')} disabled={!courses.some(c => c.owner_email)}>Enrol students</Button>
            <Button variant="primary" onClick={() => setShowAddCourse(true)}><Plus size={18} aria-hidden="true" />Add course</Button>
          </>
        ) : activeTab === 'users' && (
          <>
            <Button onClick={() => setShowImport(true)}>Import CSV</Button>
            <Button variant="primary" onClick={() => setShowCreateModal(true)}><Plus size={18} aria-hidden="true" />Add person</Button>
          </>
        )}
      >
        {tab.lede}
      </PageHead>

        {activeTab === 'overview' && (
          <>
            {statsLoading ? (
              <Loading label="Loading totals" lines={2} />
            ) : statsError && !stats ? (
              <Notice onRetry={() => refetchStats()}>Couldn’t load the totals.</Notice>
            ) : stats && (
              <p className={styles.totals}>
                <strong>{stats.total_users.toLocaleString()}</strong> people share <strong>{stats.total_courses.toLocaleString()}</strong> courses.
                The tutor has read <strong>{stats.total_documents.toLocaleString()}</strong> documents and held{' '}
                <strong>{stats.total_conversations.toLocaleString()}</strong> conversations.
              </p>
            )}

            {unowned.length > 0 && (
              <Notice tone="warn">
                {unowned.length === 1 ? `${unowned[0].course_name} has` : `${unowned.length} courses have`} no faculty owner, so students can’t join.{' '}
                <Link href="/admin/dashboard?tab=courses" className={styles.linkBtn}>Assign an owner</Link>
              </Notice>
            )}

            {!!stats?.courses_without_documents?.length && (
              <Notice tone="warn">
                {listed(stats.courses_without_documents)} {stats.courses_without_documents.length === 1 ? 'has' : 'have'} no notes yet, so the tutor can’t answer there. The faculty owner uploads them.
              </Notice>
            )}
            {!!stats?.students_without_courses && (
              <Notice tone="warn">
                {stats.students_without_courses === 1 ? '1 student isn’t' : `${stats.students_without_courses} students aren’t`} in any course, so they have nothing to open.{' '}
                <Link href="/admin/dashboard?tab=users" className={styles.linkBtn}>Assign courses</Link>
              </Notice>
            )}

            {stats?.questions_per_day && (
              <section className={styles.section} aria-labelledby="use-title">
                <h2 id="use-title" className={styles.sectionTitle}>Questions to the tutor, last 14 days</h2>
                <p>{stats.active_students_7d === 1 ? '1 person' : `${stats.active_students_7d} people`} studied in the last 7 days.</p>
                {Object.keys(stats.questions_per_day).length > 0
                  ? <DayChart perDay={stats.questions_per_day} last={14} />
                  : <Empty>No questions in the last two weeks.</Empty>}
              </section>
            )}

            <section className={styles.section}>
              <div className={styles.sectionHead}>
                <h2 className={styles.sectionTitle}>Newest people</h2>
                <Link href="/admin/dashboard?tab=users" className={styles.linkBtn}>See everyone</Link>
              </div>
              <DataTable
                ariaLabel="Newest people"
                columns={baseUserColumns}
                data={recentQuery.data?.users ?? []}
                rowKey={(u: AdminUser) => u.id}
                isLoading={recentQuery.isLoading}
                error={recentError}
                onRetry={() => recentQuery.refetch()}
                emptyMessage="No one yet."
                skeletonRows={3}
              />
            </section>
          </>
        )}

        {activeTab === 'users' && (
          <section className={styles.section} aria-label="People">
            <div className={styles.toolbar}>
              <div className={styles.searchBox}>
                <Search size={16} aria-hidden="true" />
                <input
                  type="search"
                  value={userQuery}
                  onChange={e => { setUserQuery(e.target.value); setPage(0); }}
                  placeholder="Search by name or email"
                  aria-label="Search users"
                />
              </div>
              <select
                className={styles.toolbarSelect}
                aria-label="Filter by role"
                value={roleFilter}
                onChange={e => { setRoleFilter(e.target.value as 'all' | Role); setPage(0); }}
              >
                <option value="all">All roles</option>
                <option value="student">Students</option>
                <option value="faculty">Faculty</option>
                <option value="admin">Admins</option>
              </select>
              <select
                className={styles.toolbarSelect}
                aria-label="Filter by status"
                value={statusFilter}
                onChange={e => { setStatusFilter(e.target.value as typeof statusFilter); setPage(0); }}
              >
                <option value="all">Any status</option>
                <option value="active">Active</option>
                <option value="disabled">Disabled</option>
              </select>
              <select
                className={styles.toolbarSelect}
                aria-label="Sort users"
                value={userSort}
                onChange={e => { setUserSort(e.target.value as 'newest' | 'name'); setPage(0); }}
              >
                <option value="newest">Newest first</option>
                <option value="name">Name A–Z</option>
              </select>
            </div>
            {usersQuery.data && !usersError && (
              <p className={styles.resultCount} aria-live="polite">
                {usersTotal} {filtered ? 'matching ' : ''}{usersTotal === 1 ? 'person' : 'people'}
              </p>
            )}
            <DataTable
              ariaLabel="Users"
              columns={userColumnsWithActions}
              data={users}
              rowKey={(u: AdminUser) => u.id}
              isLoading={usersQuery.isLoading}
              error={usersError}
              onRetry={() => usersQuery.refetch()}
              emptyMessage={filtered ? 'No one matches those filters.' : 'No one yet. Add the first person.'}
            />
            {pageCount > 1 && !usersError && (
              <nav className={styles.pager} aria-label="Users pages">
                <Button size="sm" onClick={() => setPage(p => Math.max(0, p - 1))} disabled={page === 0 || usersQuery.isPlaceholderData}>Previous</Button>
                <span className={styles.label} aria-live="polite">Page {page + 1} of {pageCount}</span>
                <Button size="sm" onClick={() => setPage(p => p + 1)} disabled={page + 1 >= pageCount || usersQuery.isPlaceholderData}>Next</Button>
              </nav>
            )}
          </section>
        )}

        {activeTab === 'courses' && (
          <section className={styles.section} aria-label="Courses">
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
            </div>
            {facultyQuery.isError && !facultyQuery.data && (
              <Notice onRetry={() => facultyQuery.refetch()}>Couldn’t load the faculty list, so owners can’t be changed.</Notice>
            )}
            {coursesQuery.data && (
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
              emptyMessage={courses.length === 0 ? 'No courses yet. Add one here, or faculty can add their own.' : 'No courses match your search.'}
            />
          </section>
        )}

        {activeTab === 'lockouts' && (
          <section className={styles.section} aria-label="Lockouts">
            <LockoutsPanel />
          </section>
        )}

      {assignUser && (
        <AssignCoursesModal
          user={assignUser}
          courses={courses}
          coursesLoading={coursesQuery.isLoading}
          coursesError={coursesError}
          onRetryCourses={() => coursesQuery.refetch()}
          onClose={() => setAssignUser(null)}
        />
      )}
      {roleUser && <ChangeRoleModal user={roleUser} onClose={() => setRoleUser(null)} />}
      {passwordUser && <ResetPasswordModal user={passwordUser} onClose={() => setPasswordUser(null)} />}

      {statusTarget && (
        <ConfirmModal
          title={statusTarget.status === 'active' ? `Disable ${statusTarget.name}?` : `Enable ${statusTarget.name}?`}
          message={statusTarget.status === 'active'
            ? `${statusTarget.email} won’t be able to sign in until you enable the account again.`
            : `${statusTarget.email} will be able to sign in again.`}
          confirmLabel={statusTarget.status === 'active' ? 'Disable' : 'Enable'}
          danger={statusTarget.status === 'active'}
          pending={statusMutation.isPending}
          error={statusMutation.isError ? getErrorMessage(statusMutation.error, 'Couldn’t update user') : undefined}
          onConfirm={() => statusMutation.mutate(statusTarget)}
          onClose={() => setStatusConfirm(null)}
        />
      )}

      {signOutUser && (
        <ConfirmModal
          title={`Sign ${signOutUser.name} out everywhere?`}
          message={`Every device where ${signOutUser.email} is signed in has to sign in again. Their password stays the same; reset it instead if someone else may know it.`}
          confirmLabel="Sign out everywhere"
          pending={signOutMutation.isPending}
          error={signOutMutation.isError ? getErrorMessage(signOutMutation.error, 'Couldn’t sign the user out') : undefined}
          onConfirm={() => signOutMutation.mutate(signOutUser)}
          onClose={() => setSignOutUser(null)}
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
          error={ownerMutation.isError ? getErrorMessage(ownerMutation.error, 'Couldn’t update course owner') : undefined}
          onConfirm={() => ownerMutation.mutate(ownerConfirm)}
          onClose={() => setOwnerConfirm(null)}
        />
      )}

      {deleteUser && (() => {
        const owned = courses.filter(c => c.owner_email?.toLowerCase() === deleteUser.email.toLowerCase()).map(c => c.course_code);
        return (
          <ConfirmModal
            title={`Delete ${deleteUser.name}?`}
            message={`${deleteUser.email} won’t be able to sign in, and their course enrolments go too.${owned.length ? ` ${owned.join(', ')} will have no owner until you pick a new one.` : ''} This can’t be undone.`}
            confirmLabel="Delete account"
            danger
            pending={deleteMutation.isPending}
            error={deleteMutation.isError ? getErrorMessage(deleteMutation.error, 'Couldn’t delete the account') : undefined}
            onConfirm={() => deleteMutation.mutate(deleteUser)}
            onClose={() => setDeleteUser(null)}
          />
        );
      })()}

      {enrolCourse !== undefined && (
        <BulkEnrolModal courses={courses} initialCourse={enrolCourse} onClose={() => setEnrolCourse(undefined)} />
      )}
      {studentsCourse && (
        <CourseStudentsModal
          course={studentsCourse}
          onClose={() => setStudentsCourse(null)}
          onAddStudents={() => { setEnrolCourse(studentsCourse.course_code); setStudentsCourse(null); }}
        />
      )}
      {editCourse && (
        <EditCourseModal
          course={editCourse}
          onClose={() => setEditCourse(null)}
          onSaved={() => queryClient.invalidateQueries({ queryKey: ['courses'] })}
        />
      )}
      <AddCourseModal
        isOpen={showAddCourse}
        onClose={() => setShowAddCourse(false)}
        onSuccess={() => {
          queryClient.invalidateQueries({ queryKey: ['courses'] });
          queryClient.invalidateQueries({ queryKey: ['admin-stats'] });
        }}
        owners={facultyUsers}
      />

      {showImport && <BulkImportModal onClose={() => setShowImport(false)} />}
      <CreateUserModal isOpen={showCreateModal} onClose={() => setShowCreateModal(false)} />
    </AppShell>
  );
}
