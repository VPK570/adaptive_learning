import { api } from './client';

export interface AdminUser {
  id: string;
  email: string;
  role: string;
  name: string;
  status: string;
  created_at: string | null;
}

export interface AdminStats {
  total_users: number;
  total_courses: number;
  total_documents: number;
  total_conversations: number;
  /** UTC day -> questions to the tutor, for the last 14 days. */
  questions_per_day: Record<string, number>;
  active_students_7d: number;
  courses_without_documents: string[];
  students_without_courses: number;
}

export interface AdminCreateUserRequest {
  email: string;
  password: string;
  role: 'student' | 'faculty' | 'admin';
  name?: string;
}

export interface AdminUpdateUserRequest {
  role?: 'student' | 'faculty' | 'admin';
  is_active?: boolean;
  password?: string;
}

export interface AdminUserQuery {
  q?: string;
  role?: 'student' | 'faculty' | 'admin';
  status?: 'active' | 'disabled';
  sort?: 'newest' | 'name';
  limit?: number;
  offset?: number;
}

export interface AdminUserPage {
  users: AdminUser[];
  /** Matching users before paging. */
  total: number;
}

/** One rejected line of a bulk-import CSV. */
export interface BulkRowError {
  line: number;
  email: string | null;
  errors: string[];
}

interface Lockout {
  ip: string;
  failures: number;
  locked: boolean;
  /** Seconds until unlocked; 0 when not locked. */
  retry_after: number;
}

export interface Lockouts {
  accounts: (Lockout & { email: string })[];
  ips: Lockout[];
  total_accounts: number;
  total_ips: number;
  limits: { per_account: number; per_ip: number; window_seconds: number };
}

/** Hashing up to 500 passwords can outlast the default 60s client timeout on a busy server. */
const BULK_TIMEOUT_MS = 300_000;

export interface BulkEnrolResult {
  course_code: string;
  dry_run: boolean;
  to_enrol: string[];
  already_enrolled: string[];
  unknown: string[];
  not_student: { email: string; role: string }[];
  invalid: string[];
  duplicates: string[];
  enrolled: number;
}

export interface CourseEnrolment {
  email: string;
  name: string;
  user_id: string | null;
  assigned_by: string | null;
  created_at: string | null;
}

/** Most emails the backend accepts in one bulk enrolment. */
export const MAX_BULK_ENROL = 1000;

export const adminApi = {
  listUsers: (params: AdminUserQuery = {}, signal?: AbortSignal): Promise<AdminUserPage> =>
    api.get<AdminUser[]>('/admin/users', { params, signal }).then(r => ({
      users: r.data,
      total: Number(r.headers['x-total-count'] ?? r.data.length),
    })),
  /** All or nothing: a 422/409 body carries `errors: BulkRowError[]`. */
  bulkCreateUsers: (file: File) => {
    const body = new FormData();
    body.append('file', file);
    return api.post<{ created: number; users: AdminUser[] }>('/admin/users/bulk', body, {
      headers: { 'Content-Type': 'multipart/form-data' }, timeout: BULK_TIMEOUT_MS,
    }).then(r => r.data);
  },
  signOutUser: (userId: string) => api.post(`/admin/users/${userId}/sign-out`).then(r => r.data),
  getLockouts: (signal?: AbortSignal) => api.get<Lockouts>('/admin/users/lockouts', { signal }).then(r => r.data),
  clearLockout: (target: { email?: string; ip?: string }) =>
    api.post<{ cleared: number }>('/admin/users/lockouts/clear', target).then(r => r.data),
  getStats: () => api.get<AdminStats>('/admin/stats').then(r => r.data),
  createUser: (data: AdminCreateUserRequest) => api.post<AdminUser>('/admin/users', data).then(r => r.data),
  updateUser: (userId: string, data: AdminUpdateUserRequest) => api.patch<AdminUser>(`/admin/users/${userId}`, data).then(r => r.data),
  /** Delete an account; courses it owned come back unassigned. */
  deleteUser: (userId: string) =>
    api.delete<{ status: string; id: string; unassigned_courses: string[] }>(`/admin/users/${userId}`).then(r => r.data),
  getUserCourses: (userId: string) => api.get<{ course_codes: string[] }>(`/admin/users/${userId}/courses`).then(r => r.data),
  /** Remove a course's owning faculty member (PUT /courses/{code} can only set one). */
  unassignCourseOwner: (courseCode: string) =>
    api.delete<{ status: string; course_code: string }>(`/admin/courses/${encodeURIComponent(courseCode)}/owner`).then(r => r.data),
  setUserCourses: (userId: string, courseCodes: string[]) =>
    api.put<{ course_codes: string[] }>(`/admin/users/${userId}/courses`, { course_codes: courseCodes }).then(r => r.data),
  /** Preview (dryRun) or apply a bulk enrolment. Only adds enrolments, never removes them. */
  bulkEnrol: (courseCode: string, emails: string[], dryRun: boolean) =>
    api.post<BulkEnrolResult>(`/admin/courses/${encodeURIComponent(courseCode)}/enrol`, { emails, dry_run: dryRun }).then(r => r.data),
  listCourseEnrolments: (courseCode: string) =>
    api.get<CourseEnrolment[]>(`/admin/courses/${encodeURIComponent(courseCode)}/enrolments`).then(r => r.data),
  removeCourseEnrolment: (courseCode: string, email: string) =>
    api.delete(`/admin/courses/${encodeURIComponent(courseCode)}/enrolments`, { params: { email } }).then(() => undefined),
};
