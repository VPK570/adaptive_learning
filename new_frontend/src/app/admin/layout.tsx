import { Suspense } from 'react';
import RoleGate from '../components/RoleGate';
import { BoardLoading } from '../components/StatusPage';

export default function AdminLayout({ children }: { children: React.ReactNode }) {
  return (
    <RoleGate role="admin">
      <Suspense fallback={<BoardLoading />}>{children}</Suspense>
    </RoleGate>
  );
}
