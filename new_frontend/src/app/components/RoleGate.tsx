"use client";

import { useEffect, useSyncExternalStore } from 'react';
import { useRouter } from 'next/navigation';
import { useAuthStore } from '@/lib/store/authStore';

type Role = 'student' | 'faculty' | 'admin';

const HOME: Record<Role, string> = {
  student: '/student/dashboard',
  faculty: '/faculty/dashboard',
  admin: '/admin/dashboard',
};

const subscribe = () => () => {};
/** false during SSR and the hydration render, true afterwards — keeps server and client markup identical. */
function useIsClient() {
  return useSyncExternalStore(subscribe, () => true, () => false);
}

function GateFallback() {
  return (
    <div
      role="status"
      aria-live="polite"
      style={{ minHeight: '100dvh', display: 'grid', placeItems: 'center', color: 'var(--color-text-secondary)' }}
    >
      Loading…
    </div>
  );
}

/**
 * Client-side guard for a role's pages. Waits for the persisted session to load
 * before deciding, so a refresh no longer bounces through the login page.
 * The backend still enforces roles on every request; this only routes the UI.
 */
export default function RoleGate({ role, children }: { role: Role; children: React.ReactNode }) {
  const isClient = useIsClient();
  const hasHydrated = useAuthStore(s => s.hasHydrated);
  const isAuthenticated = useAuthStore(s => s.isAuthenticated);
  const userRole = useAuthStore(s => s.user?.role) as Role | undefined;
  const router = useRouter();

  const ready = isClient && hasHydrated;
  const allowed = isAuthenticated && userRole === role;

  useEffect(() => {
    if (!ready) return;
    if (!isAuthenticated) {
      router.replace('/?redirect=' + encodeURIComponent(window.location.pathname + window.location.search));
    } else if (userRole !== role) {
      // Unknown or missing role: send back to login rather than letting it through.
      router.replace(userRole && HOME[userRole] ? HOME[userRole] : '/');
    }
  }, [ready, isAuthenticated, userRole, role, router]);

  if (!ready || !allowed) return <GateFallback />;
  return <>{children}</>;
}
