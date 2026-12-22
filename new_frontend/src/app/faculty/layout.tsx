"use client";

import { Suspense } from 'react';
import RoleGate from '../components/RoleGate';

export default function FacultyLayout({ children }: { children: React.ReactNode }) {
  return (
    <RoleGate role="faculty">
      <Suspense fallback={<div role="status" style={{ padding: '40px', textAlign: 'center', color: 'var(--color-text-secondary)' }}>Loading…</div>}>
        {children}
      </Suspense>
    </RoleGate>
  );
}
