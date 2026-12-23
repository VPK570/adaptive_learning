import { api } from './client';
import type { User, UpdateUserRequest } from './types';

export const usersApi = {
  getMe: () => api.get<User>('/users/me').then(r => r.data),
  updateMe: (data: UpdateUserRequest) => api.put<User>('/users/me', data).then(r => r.data),
  /** Signs out every other session; returns a fresh token for this one. */
  changePassword: (current_password: string, new_password: string) =>
    api.post<{ access_token: string }>('/users/me/password', { current_password, new_password }).then(r => r.data),
};
