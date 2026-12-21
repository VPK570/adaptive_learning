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

export const adminApi = {
  listUsers: () => api.get<AdminUser[]>('/admin/users').then(r => r.data),
  getStats: () => api.get<AdminStats>('/admin/stats').then(r => r.data),
  createUser: (data: AdminCreateUserRequest) => api.post<AdminUser>('/admin/users', data).then(r => r.data),
  updateUser: (userId: string, data: AdminUpdateUserRequest) => api.patch<AdminUser>(`/admin/users/${userId}`, data).then(r => r.data),
  getUserCourses: (userId: string) => api.get<{ course_codes: string[] }>(`/admin/users/${userId}/courses`).then(r => r.data),
  /** Remove a course's owning faculty member (PUT /courses/{code} can only set one). */
  unassignCourseOwner: (courseCode: string) =>
    api.delete<{ status: string; course_code: string }>(`/admin/courses/${encodeURIComponent(courseCode)}/owner`).then(r => r.data),
  setUserCourses: (userId: string, courseCodes: string[]) =>
    api.put<{ course_codes: string[] }>(`/admin/users/${userId}/courses`, { course_codes: courseCodes }).then(r => r.data),
};
