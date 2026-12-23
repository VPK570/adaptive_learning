import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import { authApi } from '@/lib/api/auth';

interface User {
  email: string;
  role: string;
  name: string;
}

interface AuthState {
  token: string | null;
  user: User | null;
  isAuthenticated: boolean;
  /** True once the persisted session has been read from localStorage. */
  hasHydrated: boolean;
  setHasHydrated: (v: boolean) => void;
  login: (email: string, password: string) => Promise<void>;
  /** `reason: 'expired'` sends the user back to login with a notice and a return path. */
  logout: (reason?: 'expired') => void;
}

export const useAuthStore = create<AuthState>()(
  persist(
    (set) => ({
      token: null,
      user: null,
      isAuthenticated: false,
      hasHydrated: false,
      setHasHydrated: (v: boolean) => set({ hasHydrated: v }),

      login: async (email: string, password: string) => {
        const res = await authApi.login(email, password);
        const token = res.access_token;
        const role = res.role;
        set({
          token,
          user: { email, role, name: res.name || email.split('@')[0] },
          isAuthenticated: true,
        });
      },

      logout: (reason?: 'expired') => {
        set({ token: null, user: null, isAuthenticated: false });
        if (reason === 'expired') {
          const here = window.location.pathname + window.location.search;
          if (window.location.pathname === '/') return;
          // Full reload on purpose: drops every cached query from the old session.
          // eslint-disable-next-line @next/next/no-location-assign-relative-destination
          window.location.href = `/?expired=1&redirect=${encodeURIComponent(here)}`;
          return;
        }
        // eslint-disable-next-line @next/next/no-location-assign-relative-destination
        window.location.href = '/';
      },

    }),
    {
      name: 'uniauth',
      partialize: (state) => ({ token: state.token, user: state.user, isAuthenticated: state.isAuthenticated }),
      merge: (persisted, current) => ({
        ...current,
        ...(persisted as object),
        isAuthenticated: !!((persisted as Record<string, unknown>)?.token),
      }),
      onRehydrateStorage: () => (state) => {
        state?.setHasHydrated(true);
      },
    }
  )
);

/**
 * Keep open tabs on one session. Without this, a tab holding the token from before a password
 * change (or another tab's sign-out) hits a 401 and logs out, wiping the newer session too.
 */
if (typeof window !== 'undefined') {
  window.addEventListener('storage', async (e) => {
    if (e.key !== 'uniauth' && e.key !== null) return; // null: localStorage.clear()
    const before = useAuthStore.getState();
    await useAuthStore.persist.rehydrate();
    if (e.newValue === null) useAuthStore.setState({ token: null, user: null, isAuthenticated: false });
    const after = useAuthStore.getState();
    // Signed out or switched account elsewhere: reload to drop this session's cached queries.
    if (before.isAuthenticated && before.user?.email !== after.user?.email) window.location.reload();
  });
}
