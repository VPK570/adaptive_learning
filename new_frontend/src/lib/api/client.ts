import axios from 'axios';
import { useAuthStore } from '@/lib/store/authStore';

export const api = axios.create({
  baseURL: '',
  timeout: 60_000,
});

api.interceptors.request.use((config) => {
  const token = useAuthStore.getState().token;
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

api.interceptors.response.use(
  (res) => res,
  (err) => {
    const url = err.config?.url || '';
    const isLoginRequest = url.startsWith('/auth/login') || url.startsWith('/auth/register');
    if (err.response?.status === 401 && !isLoginRequest) {
      // Only an expired/invalid session of a logged-in user: say so and come back here after login.
      if (useAuthStore.getState().isAuthenticated) useAuthStore.getState().logout('expired');
    }
    return Promise.reject(err);
  }
);

export async function downloadAuthenticatedFile(path: string, filename: string) {
  const res = await api.get(path, { responseType: 'blob' });
  const url = URL.createObjectURL(res.data);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  // Firefox/Safari start the download asynchronously; revoking right away can cancel it.
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

export async function openAuthenticatedFile(path: string, page?: number) {
  const popup = window.open('', '_blank');
  if (popup) {
    try {
      popup.document.title = 'Loading…';
      popup.document.body.textContent = 'Loading document…';
    } catch { /* cross-origin or blocked: ignore */ }
  }
  try {
    const res = await api.get(path, { responseType: 'blob' });
    const url = URL.createObjectURL(res.data);
    const target = page ? `${url}#page=${page}` : url;
    if (popup) popup.location.href = target;
    else window.location.href = target;
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
  } catch (err) {
    popup?.close();
    throw err;
  }
}
