"use client";

import React from 'react';
import AppShell from '@/app/components/AppShell';
import RadialProgress from '@/app/components/RadialProgress';
import RewardsCard from '@/app/components/RewardsCard';
import StatTile from '@/app/components/StatTile';
import CourseCard from '@/app/components/CourseCard';
import { useQuery } from '@tanstack/react-query';
import { coursesApi } from '@/lib/api/courses';
import { analyticsApi } from '@/lib/api/analytics';
import { useAuthStore } from '@/lib/store/authStore';
import { getErrorMessage } from '@/lib/errors';
import styles from './Dashboard.module.css';

export default function StudentDashboard() {
  const user = useAuthStore(s => s.user);
  const coursesQuery = useQuery({
    queryKey: ['courses'],
    queryFn: ({ signal }) => coursesApi.list(signal),
    staleTime: 30_000,
  });
  const courses = coursesQuery.data ?? [];

  const statsQuery = useQuery({
    queryKey: ['my-stats'],
    queryFn: ({ signal }) => analyticsApi.getMyStats(signal),
    staleTime: 30_000,
    refetchOnWindowFocus: true,
  });
  const stats = statsQuery.data;

  const userName = user?.name?.split(' ')[0] || 'Student';
  const overall = stats?.courses.length
    ? Math.round(stats.courses.reduce((s, c) => s + c.overall_mastery, 0) / stats.courses.length * 100)
    : 0;
  // Show a dash rather than a fake 0 while the numbers are loading or failed to load.
  const statValue = (n: number | undefined) => (stats ? String(n ?? 0) : '—');
  const courseCards = courses.map(c => ({
    id: c.course_code,
    title: c.course_name,
    description: c.description,
    color: 'primary',
    docCount: c.doc_count || 0,
  }));

  return (
    <AppShell navRole="student" activeNavKey="dashboard" topBarVariant="search">
      <div className={styles.container}>
        <header className={styles.header}>
          <div className={styles.welcomeBlock}>
            <h1 className={styles.greeting}>Welcome back, {userName}</h1>
            <p className={styles.subtitle}>Here&apos;s where you left off. Keep up the momentum.</p>
          </div>
        </header>

        <section className={styles.statsSection} aria-label="Your study stats" aria-busy={statsQuery.isLoading}>
          <div className={styles.radialWrapper}>
            <RadialProgress percent={overall} label="Overall" />
          </div>

          <div className={styles.statColumn}>
            {statsQuery.isError && (
              <div className={styles.errorBox} role="alert">
                <span>{getErrorMessage(statsQuery.error, "Couldn't load your stats.")}</span>
                <button
                  type="button"
                  className={styles.retryBtn}
                  onClick={() => statsQuery.refetch()}
                  disabled={statsQuery.isFetching}
                >
                  {statsQuery.isFetching ? 'Retrying…' : 'Try again'}
                </button>
              </div>
            )}
            {/* Streak lives in the rewards card below (one source of truth), so it isn't repeated here. */}
            <div className={styles.statGrid}>
              <StatTile iconName="CheckCircle" value={statValue(stats?.active_days)} label="Active days" accent="primary" />
              <StatTile iconName="Award" value={statValue(stats?.total_quizzes)} label="Quizzes taken" accent="secondary" />
              <StatTile
                iconName="BookOpen"
                value={coursesQuery.data ? String(courses.length) : '—'}
                label="Courses enrolled"
                accent="tertiary"
              />
            </div>
          </div>
        </section>

        <RewardsCard courses={courses} />

        <section className={styles.coursesSection}>
          <div className={styles.sectionHeader}>
            <h2 className={styles.sectionTitle}>Continue Learning</h2>
          </div>

          {coursesQuery.isLoading ? (
            <div className={styles.courseGrid} aria-busy="true" aria-label="Loading courses">
              {[1, 2, 3].map(i => <div key={i} className={styles.skeletonCard} />)}
            </div>
          ) : coursesQuery.isError ? (
            <div className={styles.errorBox} role="alert">
              <span>{getErrorMessage(coursesQuery.error, "Couldn't load your courses.")}</span>
              <button
                type="button"
                className={styles.retryBtn}
                onClick={() => coursesQuery.refetch()}
                disabled={coursesQuery.isFetching}
              >
                {coursesQuery.isFetching ? 'Retrying…' : 'Try again'}
              </button>
            </div>
          ) : courseCards.length === 0 ? (
            <div className={styles.emptyBox}>
              <p className={styles.emptyTitle}>You aren&apos;t enrolled in any courses yet.</p>
              <p className={styles.emptyText}>
                Ask your administrator to enrol you in your courses. It will show up here as soon as you&apos;re enrolled.
              </p>
            </div>
          ) : (
            <div className={styles.courseGrid}>
              {courseCards.map(course => (
                <CourseCard key={course.id} course={course} variant="student" />
              ))}
            </div>
          )}
        </section>
      </div>
    </AppShell>
  );
}
