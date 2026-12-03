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
};
