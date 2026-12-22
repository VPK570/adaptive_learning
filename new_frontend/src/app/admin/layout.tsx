"use client";

import { Suspense } from 'react';
import RoleGate from '../components/RoleGate';

export default function AdminLayout({ children }: { children: React.ReactNode }) {
  return (
    <RoleGate role="admin">
      <Suspense fallback={<div role="status" style={{ padding: '40px', textAlign: 'center', color: 'var(--color-text-secondary)' }}>Loading…</div>}>
        {children}
      </Suspense>
    </RoleGate>
  );
}
