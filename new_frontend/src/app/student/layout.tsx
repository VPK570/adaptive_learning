"use client";

import { Suspense } from 'react';
import RoleGate from '../components/RoleGate';

export default function StudentLayout({ children }: { children: React.ReactNode }) {
  return (
    <RoleGate role="student">
      <Suspense fallback={<div role="status" style={{ padding: '40px', textAlign: 'center', color: 'var(--color-text-secondary)' }}>Loading…</div>}>
        {children}
      </Suspense>
    </RoleGate>
  );
}
