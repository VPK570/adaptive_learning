"use client";

import React, { useEffect } from 'react';
import { useRouter } from 'next/navigation';
import { useQuery } from '@tanstack/react-query';
import AppShell from './AppShell';
import { collabApi } from '@/lib/api/collab';
import styles from './ProjectsHome.module.css';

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

  const subtitle = navRole === 'faculty'
    ? 'Post course projects, mentor teams and review their progress.'
    : 'Team up with classmates on course projects.';

  return (
    <AppShell navRole={navRole} activeNavKey="projects" topBarVariant="search">
      <div className={styles.container}>
        <header className={styles.header}>
          <h1 className={styles.pageTitle}>Projects</h1>
          <p className={styles.pageSubtitle}>{subtitle}</p>
        </header>
        <section className={styles.empty}>
          <p className={styles.emptyTitle}>No projects yet</p>
          <p className={styles.emptyText}>Project creation and team matching are on the way.</p>
        </section>
      </div>
    </AppShell>
  );
}
