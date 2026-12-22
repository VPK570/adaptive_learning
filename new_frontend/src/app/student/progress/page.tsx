"use client";

import React, { useMemo } from 'react';
import Link from 'next/link';
import { useQuery, useQueries } from '@tanstack/react-query';
import { ChevronRight } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import StatTile from '@/app/components/StatTile';
import { coursesApi } from '@/lib/api/courses';
import { analyticsApi } from '@/lib/api/analytics';
import { getErrorMessage } from '@/lib/errors';
import styles from './Progress.module.css';

type CourseItem = { course: string; text: string };

function ErrorBox({ message, onRetry, retrying }: { message: string; onRetry: () => void; retrying: boolean }) {
  return (
    <div className={styles.errorBox} role="alert">
      <span>{message}</span>
      <button type="button" className={styles.retryBtn} onClick={onRetry} disabled={retrying}>
        {retrying ? 'Retrying…' : 'Try again'}
      </button>
    </div>
  );
}

function dedupe(items: CourseItem[]) {
  const seen = new Set<string>();
  return items.filter(i => {
    const key = `${i.course}\u0000${i.text}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

export default function LearningProgress() {
  const coursesQuery = useQuery({
    queryKey: ['courses'],
    queryFn: ({ signal }) => coursesApi.list(signal),
    staleTime: 30_000,
  });
  const courses = useMemo(() => coursesQuery.data ?? [], [coursesQuery.data]);

  const analyticsResults = useQueries({
    queries: courses.map(c => ({
      queryKey: ['analytics', c.course_code],
      queryFn: ({ signal }: { signal: AbortSignal }) => analyticsApi.getMy(c.course_code, signal),
      staleTime: 30_000,
    })),
  });

  const { weakTopics, revisionItems, loading, failed } = useMemo(() => {
    const topics: CourseItem[] = [];
    const revisions: CourseItem[] = [];
    const failedResults: typeof analyticsResults = [];
    analyticsResults.forEach((result, i) => {
      const course = courses[i]?.course_code ?? '';
      if (result.isError) failedResults.push(result);
      (result.data?.weak_topics ?? []).forEach(text => topics.push({ course, text }));
      (result.data?.suggested_revision ?? []).forEach(text => revisions.push({ course, text }));
    });
    return {
      weakTopics: dedupe(topics),
      revisionItems: dedupe(revisions),
      loading: coursesQuery.isLoading || analyticsResults.some(r => r.isLoading),
      failed: failedResults,
    };
  }, [analyticsResults, courses, coursesQuery.isLoading]);

  const retryAnalytics = () => failed.forEach(r => r.refetch());
  const retryingAnalytics = failed.some(r => r.isFetching);
  const analyticsError = failed.length > 0
    ? (failed.length === analyticsResults.length
      ? getErrorMessage(failed[0].error, "Couldn't load your progress.")
      : `Couldn't load progress for ${failed.length} of ${analyticsResults.length} courses.`)
    : null;

  const statsQuery = useQuery({
    queryKey: ['my-stats'],
    queryFn: ({ signal }) => analyticsApi.getMyStats(signal),
    staleTime: 30_000,
    refetchOnWindowFocus: true,
  });
  const stats = statsQuery.data;

  const overallPct = stats?.courses.length
    ? Math.round(stats.courses.reduce((s, c) => s + c.overall_mastery, 0) / stats.courses.length * 100)
    : 0;

  const statTiles = [
    { icon: 'Award', value: stats ? `${overallPct}%` : '—', label: 'Overall mastery', accent: 'primary' as const },
    { icon: 'Clock', value: stats ? String(stats.active_days ?? 0) : '—', label: 'Active days', accent: 'secondary' as const },
    { icon: 'BookOpen', value: coursesQuery.data ? String(courses.length) : '—', label: 'Courses enrolled', accent: 'tertiary' as const },
  ];

  const noCourses = coursesQuery.isSuccess && courses.length === 0;

  return (
    <AppShell
      navRole="student"
      activeNavKey="progress"
      topBarVariant="search"
    >
      <div className={styles.container}>
        <header className={styles.header}>
          <h1 className={styles.pageTitle}>Learning Progress</h1>
          <p className={styles.pageSubtitle}>Track your growth, identify weak spots, and focus your study time.</p>
        </header>

        {statsQuery.isError && (
          <ErrorBox
            message={getErrorMessage(statsQuery.error, "Couldn't load your stats.")}
            onRetry={() => statsQuery.refetch()}
            retrying={statsQuery.isFetching}
          />
        )}

        <section className={styles.statsRow} aria-label="Your study stats" aria-busy={statsQuery.isLoading}>
          {statTiles.map(stat => (
            <StatTile key={stat.label} iconName={stat.icon} value={stat.value} label={stat.label} accent={stat.accent} />
          ))}
        </section>

        {coursesQuery.isError ? (
          <ErrorBox
            message={getErrorMessage(coursesQuery.error, "Couldn't load your courses.")}
            onRetry={() => coursesQuery.refetch()}
            retrying={coursesQuery.isFetching}
          />
        ) : noCourses ? (
          <div className={styles.emptyBox}>
            <p className={styles.emptyText}>
              You aren&apos;t enrolled in any courses yet. Ask your administrator to enrol you, then your progress shows up here.
            </p>
            <Link href="/student/dashboard" className={styles.actionLink}>
              Go to dashboard <ChevronRight size={16} aria-hidden="true" />
            </Link>
          </div>
        ) : (
          <>
            {analyticsError && (
              <ErrorBox message={analyticsError} onRetry={retryAnalytics} retrying={retryingAnalytics} />
            )}

            <section className={styles.middleRow}>
              <div className={styles.topicsColumn}>
                <h2 className={styles.sectionTitle}>Weak Topics</h2>
                {loading ? (
                  <div className={styles.skeletonList} aria-busy="true" aria-label="Loading weak topics">
                    {[1, 2, 3].map(i => <div key={i} className={styles.skeletonRow} />)}
                  </div>
                ) : (
                  <div className={styles.topicsList}>
                    {weakTopics.length === 0 ? (
                      <div className={styles.emptyBox}>
                        <p className={styles.emptyText}>
                          {analyticsError
                            ? 'Nothing to show for the courses that loaded.'
                            : 'No weak topics yet. Take a quiz so we can find where to focus.'}
                        </p>
                        <Link href="/student/quiz" className={styles.actionLink}>
                          Take a quiz <ChevronRight size={16} aria-hidden="true" />
                        </Link>
                      </div>
                    ) : (
                      weakTopics.map(topic => (
                        <div key={`${topic.course}-${topic.text}`} className={styles.topicItem}>
                          <div className={styles.topicText}>
                            <span className={styles.topicName}>{topic.text}</span>
                            <span className={styles.courseTag}>{topic.course}</span>
                          </div>
                          <Link
                            href={`/student/quiz?course=${encodeURIComponent(topic.course)}&topic=${encodeURIComponent(topic.text)}`}
                            className={styles.actionLink}
                          >
                            Practice <ChevronRight size={16} aria-hidden="true" />
                          </Link>
                        </div>
                      ))
                    )}
                  </div>
                )}
              </div>
            </section>

            <section className={styles.revisionSection}>
              <h2 className={styles.sectionTitle}>Recommended for Revision</h2>
              {loading ? (
                <div className={styles.skeletonCards} aria-busy="true" aria-label="Loading revision suggestions">
                  {[1, 2, 3].map(i => <div key={i} className={styles.skeletonCard} />)}
                </div>
              ) : revisionItems.length === 0 ? (
                <div className={styles.emptyBox}>
                  <p className={styles.emptyText}>
                    No revision suggestions yet. Ask the tutor questions in a course and suggestions will appear here.
                  </p>
                  <Link href="/student/dashboard" className={styles.actionLink}>
                    Open a course <ChevronRight size={16} aria-hidden="true" />
                  </Link>
                </div>
              ) : (
                <div className={styles.revisionGrid}>
                  {revisionItems.map(item => (
                    <div key={`${item.course}-${item.text}`} className={styles.revisionCard}>
                      <div className={styles.revisionContent}>
                        <span className={styles.courseTag}>{item.course}</span>
                        <p className={styles.revisionNote}>{item.text}</p>
                      </div>
                      <Link href={`/student/courses/${encodeURIComponent(item.course)}`} className={styles.actionLink}>
                        Review <ChevronRight size={16} aria-hidden="true" />
                      </Link>
                    </div>
                  ))}
                </div>
              )}
            </section>
          </>
        )}
      </div>
    </AppShell>
  );
}
