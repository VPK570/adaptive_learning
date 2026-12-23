"use client";

import React, { useEffect } from 'react';
import { useRouter } from 'next/navigation';
import { useQuery } from '@tanstack/react-query';
import AppShell from './AppShell';
import { Empty, PageHead } from './ui';
import { collabApi } from '@/lib/api/collab';

/**
 * Landing page for collaboration projects, shared by /student/projects and
 * /faculty/projects. Placeholder until the projects UI is ported (see
 * docs/COLLAB_PORT.md). Sends the user back to their dashboard when
 * COLLAB_ENABLED is off.
 */
export default function ProjectsHome({ navRole }: { navRole: 'student' | 'faculty' }) {
  const router = useRouter();
  const { data, isLoading, isError } = useQuery({
    queryKey: ['collab-status'],
    queryFn: ({ signal }) => collabApi.status(signal),
    staleTime: 5 * 60_000,
    retry: false,
  });
  const disabled = isError || (data && !data.enabled);

  useEffect(() => {
    if (disabled) router.replace(`/${navRole}/dashboard`);
  }, [disabled, navRole, router]);

  if (isLoading || disabled) return null;

  return (
    <AppShell role={navRole} nav="projects">
      <PageHead title="Projects">
        {navRole === 'faculty'
          ? 'Post course projects, mentor teams and review their progress.'
          : 'Team up with classmates on course projects.'}
      </PageHead>
      <Empty title="No projects yet">Creating projects and matching teams isn’t available yet.</Empty>
    </AppShell>
  );
}
