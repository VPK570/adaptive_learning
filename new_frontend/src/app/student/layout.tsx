import { Suspense } from 'react';
import RoleGate from '../components/RoleGate';
import { BoardLoading } from '../components/StatusPage';

export default function StudentLayout({ children }: { children: React.ReactNode }) {
  return (
    <RoleGate role="student">
      <Suspense fallback={<BoardLoading />}>{children}</Suspense>
    </RoleGate>
  );
}
