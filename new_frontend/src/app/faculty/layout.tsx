import { Suspense } from 'react';
import RoleGate from '../components/RoleGate';
import { BoardLoading } from '../components/StatusPage';

export default function FacultyLayout({ children }: { children: React.ReactNode }) {
  return (
    <RoleGate role="faculty">
      <Suspense fallback={<BoardLoading />}>{children}</Suspense>
    </RoleGate>
  );
}
