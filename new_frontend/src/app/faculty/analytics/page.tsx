"use client";

import React, { useState } from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { useRouter, useSearchParams } from 'next/navigation';
import AppShell from '@/app/components/AppShell';
import StatTile from '@/app/components/StatTile';
import { downloadAuthenticatedFile } from '@/lib/api/client';
import { coursesApi } from '@/lib/api/courses';
import { analyticsApi } from '@/lib/api/analytics';
import { getErrorMessage } from '@/lib/errors';
import { BarChart3, Sparkles, CheckCircle, Clock, Zap, BookOpen, Check, X, ThumbsUp, AlertTriangle } from 'lucide-react';
import { useToast } from '@/app/components/ToastContext';
import styles from './Analytics.module.css';

const DAY_MS = 86_400_000;

/** UTC calendar keys (YYYY-MM-DD) for the last `days` days, oldest first. The backend buckets questions by UTC date. */
function lastNDayKeys(days: number): string[] {
  const now = Date.now();
  const keys: string[] = [];
  for (let i = days - 1; i >= 0; i--) {
    keys.push(new Date(now - i * DAY_MS).toISOString().slice(0, 10));
  }
  return keys;
}

/** Parse a YYYY-MM-DD key as a local calendar date (new Date('YYYY-MM-DD') would be UTC midnight and shift a day west of UTC). */
function parseDayKey(key: string): Date | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(key);
  if (!m) return null;
  return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
}

function dayLabel(key: string, withWeekday: boolean): string {
  const d = parseDayKey(key);
  if (!d) return key;
  return d.toLocaleDateString(undefined, withWeekday
    ? { weekday: 'short', month: 'short', day: 'numeric' }
    : { month: 'short', day: 'numeric' });
}

function formatTimestamp(ts: string | null): string {
  if (!ts) return '—';
  const cleaned = ts.replace(/^d'|'$/g, '').replace(' ', 'T');
  const d = new Date(cleaned);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}

function joinNames(names: string[]): string {
  if (names.length <= 1) return names[0] ?? '';
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
}

function weekOverWeekCaption(qpd: Record<string, number>): string | undefined {
  const keys = lastNDayKeys(14);
  const prev = keys.slice(0, 7).reduce((sum, k) => sum + (qpd[k] ?? 0), 0);
  const curr = keys.slice(7).reduce((sum, k) => sum + (qpd[k] ?? 0), 0);
  if (prev === 0) return curr > 0 ? `${curr} in the last 7 days` : undefined;
  const pct = Math.round(((curr - prev) / prev) * 100);
  return `${pct > 0 ? '+' : ''}${pct}% vs previous 7 days`;
}

export default function FacultyAnalyticsPage() {
  const [selectedCourse, setSelectedCourse] = useState('');
  const [period, setPeriod] = useState<'7D' | '30D'>('7D');
  const [downloading, setDownloading] = useState(false);
  const { showToast } = useToast();
  const router = useRouter();
  const courseParam = useSearchParams().get('course') || '';

  // Same key as the faculty dashboard, so adding a course there (which invalidates it) refreshes this list too.
  const {
    data: courses = [],
    isLoading: coursesLoading,
    isError: coursesError,
    error: coursesErr,
    refetch: refetchCourses,
  } = useQuery({
    queryKey: ['courses', 'faculty'],
    queryFn: ({ signal }) => coursesApi.list(signal),
    staleTime: 30_000,
  });

  const isKnown = (code: string) => courses.some(c => c.course_code === code);
  const courseCode =
    (isKnown(selectedCourse) && selectedCourse) ||
    (isKnown(courseParam) && courseParam) ||
    courses[0]?.course_code ||
    '';
  const currentCourse = courses.find(c => c.course_code === courseCode);

  const handleCourseChange = (code: string) => {
    setSelectedCourse(code);
    router.replace(`/faculty/analytics?course=${encodeURIComponent(code)}`, { scroll: false });
  };

  const {
    data: analytics,
    isLoading: analyticsLoading,
    isError: analyticsError,
    error: analyticsErr,
    refetch: refetchAnalytics,
    isFetching: analyticsFetching,
  } = useQuery({
    queryKey: ['analytics', courseCode],
    queryFn: ({ signal }) => analyticsApi.get(courseCode, signal),
    enabled: !!courseCode,
    staleTime: 30_000,
  });

  const handleDownloadReport = async () => {
    if (!courseCode) return;
    setDownloading(true);
    try {
      await downloadAuthenticatedFile(`/analytics/report/${encodeURIComponent(courseCode)}`, `analytics-${courseCode}.json`);
    } catch (err) {
      showToast(getErrorMessage(err, 'Failed to download report'), 'error');
    } finally {
      setDownloading(false);
    }
  };

  const header = (
    <div className={styles.pageHeader}>
      <div className={styles.headerText}>
        <h1 className={styles.pageTitle}>Faculty Analytics</h1>
        <p className={styles.pageSubtitle}>
          Deep insights into student engagement and conceptual gaps.
        </p>
      </div>
      {courses.length > 0 && (
        <div className={styles.courseSelect}>
          <label htmlFor="analytics-course" className={styles.srOnly}>Course</label>
          <select
            id="analytics-course"
            value={courseCode}
            title={currentCourse ? `${currentCourse.course_code} - ${currentCourse.course_name}` : undefined}
            onChange={(e) => handleCourseChange(e.target.value)}
          >
            {courses.map((c) => (
              <option key={c.course_code} value={c.course_code}>
                {c.course_code} - {c.course_name}
              </option>
            ))}
          </select>
        </div>
      )}
    </div>
  );

  let content: React.ReactNode;
  if (coursesLoading || (analyticsLoading && !!courseCode)) {
    content = (
      <div className={styles.loadingContainer} role="status" aria-label="Loading analytics">
        <div className={styles.spinner} />
      </div>
    );
  } else if (coursesError) {
    content = (
      <div className={styles.errorContainer} role="alert">
        <AlertTriangle size={24} />
        <p>{getErrorMessage(coursesErr, 'Failed to load your courses.')}</p>
        <button type="button" className={styles.retryBtn} onClick={() => refetchCourses()}>Try again</button>
      </div>
    );
  } else if (courses.length === 0) {
    content = (
      <div className={styles.errorContainer} style={{ color: 'var(--color-on-surface-variant)' }}>
        <p>You don&apos;t have any courses yet. Create one to start seeing analytics.</p>
        <Link href="/faculty/dashboard" className={styles.retryBtn}>Go to dashboard</Link>
      </div>
    );
  } else if (analyticsError) {
    content = (
      <div className={styles.errorContainer} role="alert">
        <AlertTriangle size={24} />
        <p>{getErrorMessage(analyticsErr, `Failed to load analytics for ${courseCode}.`)}</p>
        <button type="button" className={styles.retryBtn} onClick={() => refetchAnalytics()} disabled={analyticsFetching}>
          {analyticsFetching ? 'Retrying…' : 'Try again'}
        </button>
      </div>
    );
  } else {
    const qpd: Record<string, number> = analytics?.questions_per_day || {};
    const periodDays = period === '7D' ? 7 : 30;
    const windowKeys = lastNDayKeys(periodDays);
    const recentQpd = windowKeys.map(k => [k, qpd[k] ?? 0] as const);
    const periodTotal = recentQpd.reduce((sum, [, c]) => sum + c, 0);
    const maxCount = Math.max(...recentQpd.map(([, c]) => c), 1);

    const totalQuestions = Object.values(qpd).reduce((a, b) => a + b, 0);
    const weakTopics = analytics?.weak_topics || [];
    const suggestedRevision = analytics?.suggested_revision || [];
    const topQuestions = analytics?.top_questions || [];
    const recentQuestions = analytics?.recent_questions || [];
    const topicCoverage = analytics?.topic_coverage || [];
    const feedback = analytics?.feedback;
    const coveredTopics = topicCoverage.filter(t => t.status === 'covered');

    const weakShown = weakTopics.slice(0, 2);
    const revisionShown = suggestedRevision.slice(0, 2);

    content = (
      <>
        <div className={styles.statGrid}>
          <StatTile
            iconName="BarChart3"
            value={totalQuestions.toLocaleString()}
            label="Total Questions"
            caption={weekOverWeekCaption(qpd)}
            accent="primary"
          />
          <StatTile
            iconName="AlertTriangle"
            value={String(weakTopics.length)}
            label="Weak Topics"
            caption={weakTopics.length > 0 ? 'High priority' : 'None flagged'}
            accent="error"
          />
          <StatTile
            iconName="Lightbulb"
            value={String(suggestedRevision.length)}
            label="Suggested Revisions"
            caption="Based on trends"
            accent="secondary"
          />
        </div>

        <div className={styles.bentoGrid}>
          <div className={styles.chartCard}>
            <div className={styles.chartHeader}>
              <h3 style={{ font: 'var(--text-headline-sm)', color: 'var(--color-on-surface)' }}>Questions Volume</h3>
              <div className={styles.periodToggle} role="group" aria-label="Period">
                <button
                  type="button"
                  aria-pressed={period === '7D'}
                  className={`${styles.periodBtn} ${period === '7D' ? styles.periodBtnActive : ''}`}
                  onClick={() => setPeriod('7D')}
                >
                  7D
                </button>
                <button
                  type="button"
                  aria-pressed={period === '30D'}
                  className={`${styles.periodBtn} ${period === '30D' ? styles.periodBtnActive : ''}`}
                  onClick={() => setPeriod('30D')}
                >
                  30D
                </button>
              </div>
            </div>
            <div className={period === '30D' ? `${styles.barList} ${styles.customScrollbar}` : undefined}>
              {periodTotal > 0 && recentQpd.map(([date, count]) => {
                const pct = (count / maxCount) * 100;
                return (
                  <div key={date} className={styles.barRow}>
                    <div className={styles.barLabel}>
                      <span>{dayLabel(date, period === '7D')}</span>
                      <span className={styles.barCount}>{count} {count === 1 ? 'query' : 'queries'}</span>
                    </div>
                    <div className={styles.barTrack}>
                      <div
                        className={styles.barFill}
                        style={{ '--bar-width': `${pct}%` } as React.CSSProperties}
                      />
                    </div>
                  </div>
                );
              })}
              {periodTotal === 0 && (
                <p style={{ font: 'var(--text-body-md)', color: 'var(--color-on-surface-variant)', textAlign: 'center', padding: 'var(--space-10) 0' }}>
                  No questions in the last {periodDays} days.
                </p>
              )}
            </div>
          </div>

          <div className={styles.trendingCard}>
            <h3 style={{ font: 'var(--text-headline-sm)', color: 'var(--color-on-surface)', marginBottom: 'var(--space-6)' }}>
              Trending Questions
            </h3>
            <div className={`${styles.trendingList} ${styles.customScrollbar}`}>
              {topQuestions.map((q, i) => (
                <div key={i} className={i === 0 ? styles.trendingItemActive : styles.trendingItem}>
                  <p style={{ font: 'var(--text-body-md)', color: 'var(--color-on-surface)', marginBottom: 'var(--space-1)', overflowWrap: 'anywhere' }}>
                    &ldquo;{q.question}&rdquo;
                  </p>
                  <div className={`${styles.questionCount} ${i === 0 ? styles.questionCountActive : ''}`} style={{ color: i === 0 ? undefined : 'var(--color-on-surface-variant)' }}>
                    <span style={{ color: i === 0 ? 'inherit' : 'var(--color-on-surface-variant)', display: 'flex', alignItems: 'center', gap: 4 }}>
                      {i === 0 ? <Zap size={14} /> : <Clock size={14} />}
                    </span>
                    <span>Asked {q.count} {q.count === 1 ? 'time' : 'times'}</span>
                  </div>
                </div>
              ))}
              {topQuestions.length === 0 && (
                <p style={{ font: 'var(--text-body-md)', color: 'var(--color-on-surface-variant)', textAlign: 'center', padding: 'var(--space-10) 0' }}>
                  No trending questions yet.
                </p>
              )}
            </div>
            <button type="button" className={styles.downloadBtn} onClick={handleDownloadReport} disabled={!courseCode || downloading}>
              {downloading ? 'Downloading...' : 'Download Report'}
            </button>
          </div>
        </div>

        <div className={styles.doubleGrid}>
          <div className={styles.sectionCard}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', marginBottom: 'var(--space-6)' }}>
              <BarChart3 size={20} style={{ color: 'var(--color-error)' }} />
              <h3 style={{ font: 'var(--text-headline-sm)', color: 'var(--color-on-surface)' }}>Conceptual Gaps</h3>
            </div>
            <div className={styles.chipGroup}>
              {weakTopics.map((t) => (
                <span key={t} className={`${styles.tagChip} ${styles.tagChipError}`}>{t}</span>
              ))}
              {weakTopics.length === 0 && (
                <span style={{ font: 'var(--text-body-md)', color: 'var(--color-on-surface-variant)' }}>No weak topics identified.</span>
              )}
            </div>
            {weakTopics.length > 0 && (
              <div className={`${styles.insightBox} ${styles.insightBoxError}`}>
                <p className={styles.insightText}>
                  <strong style={{ color: 'var(--color-error)' }}>Insight:</strong> Students are struggling with {joinNames(weakShown)}
                  {weakTopics.length > weakShown.length ? ` (and ${weakTopics.length - weakShown.length} more)` : ''}.
                  Consider reviewing {weakShown.length === 1 ? 'it' : 'these topics'} in the next session.
                </p>
              </div>
            )}
          </div>

          <div className={styles.sectionCard}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', marginBottom: 'var(--space-6)' }}>
              <Sparkles size={20} style={{ color: 'var(--color-secondary)' }} />
              <h3 style={{ font: 'var(--text-headline-sm)', color: 'var(--color-on-surface)' }}>AI Suggested Actions</h3>
            </div>
            <div className={styles.chipGroup}>
              {suggestedRevision.map((t) => (
                <span key={t} className={`${styles.tagChip} ${styles.tagChipSecondary}`}>{t}</span>
              ))}
              {suggestedRevision.length === 0 && (
                <span style={{ font: 'var(--text-body-md)', color: 'var(--color-on-surface-variant)' }}>Upload materials and tag them with topics to get AI suggestions.</span>
              )}
            </div>
            {suggestedRevision.length > 0 && (
              <div className={`${styles.insightBox} ${styles.insightBoxSecondary}`}>
                <p className={styles.insightText}>
                  <strong style={{ color: 'var(--color-secondary)' }}>Recommendation:</strong> Focus on {joinNames(revisionShown)}
                  {suggestedRevision.length > revisionShown.length ? ` (and ${suggestedRevision.length - revisionShown.length} more)` : ''} to address coverage gaps before assessments.
                </p>
              </div>
            )}
          </div>
        </div>

        <div className={styles.sectionCard} style={{ marginBottom: 'var(--space-10)' }}>
          <div className={styles.cardHeading}>
            <ThumbsUp size={20} style={{ color: 'var(--color-secondary)', flexShrink: 0 }} />
            <h3 style={{ font: 'var(--text-headline-sm)', color: 'var(--color-on-surface)' }}>Answer Helpfulness</h3>
            <span className={styles.cardHeadingMeta}>
              {feedback?.total ? `${feedback.percent}% of ${feedback.total} rated` : 'No ratings yet'}
            </span>
          </div>
          {feedback?.total ? (
            <>
              <div className={styles.coverageBar}>
                <div className={styles.coverageFill} style={{ width: `${feedback.percent ?? 0}%` }} />
              </div>
              <div className={styles.coverageList}>
                {feedback.by_topic.map(item => (
                  <div key={item.topic} className={styles.coverageItem}>
                    <span className={styles.coverageTopic} title={item.topic}>{item.topic}</span>
                    <span style={{ font: 'var(--text-label-md)', color: item.percent >= 70 ? 'var(--color-secondary)' : 'var(--color-error)', flexShrink: 0 }}>
                      {item.percent}% helpful ({item.helpful}/{item.total})
                    </span>
                  </div>
                ))}
              </div>
            </>
          ) : (
            <p style={{ font: 'var(--text-body-md)', color: 'var(--color-on-surface-variant)', textAlign: 'center', padding: 'var(--space-10) 0' }}>
              Student thumbs-up/down ratings will appear here by topic.
            </p>
          )}
        </div>

        <div className={styles.sectionCard} style={{ marginBottom: 'var(--space-10)' }}>
          <div className={styles.cardHeading}>
            <BookOpen size={20} style={{ color: 'var(--color-primary)', flexShrink: 0 }} />
            <h3 style={{ font: 'var(--text-headline-sm)', color: 'var(--color-on-surface)' }}>Topic Coverage</h3>
            {topicCoverage.length > 0 && (
              <span className={styles.cardHeadingMeta}>
                {coveredTopics.length} of {topicCoverage.length} topics covered
              </span>
            )}
          </div>
          {topicCoverage.length > 0 ? (
            <>
              <div className={styles.coverageBar}>
                <div className={styles.coverageFill} style={{ width: `${(coveredTopics.length / topicCoverage.length) * 100}%` }} />
              </div>
              <div className={styles.coverageList}>
                {topicCoverage.map((t, i) => (
                  <div key={`${i}-${t.topic_name}`} className={styles.coverageItem}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', minWidth: 0 }}>
                      {t.status === 'covered'
                        ? <Check size={16} style={{ color: 'var(--color-secondary)', flexShrink: 0 }} aria-label="Covered" />
                        : <X size={16} style={{ color: 'var(--color-error)', flexShrink: 0 }} aria-label="Not covered" />
                      }
                      <span className={styles.coverageTopic} title={t.topic_name}>{t.topic_name}</span>
                      {t.module_no != null && (
                        <span className={styles.coverageBloom} style={{ flexShrink: 0 }}>Module {t.module_no}</span>
                      )}
                    </div>
                    <span style={{ font: 'var(--text-label-md)', color: 'var(--color-on-surface-variant)', flexShrink: 0 }}>
                      {t.chunk_count} chunks
                    </span>
                  </div>
                ))}
              </div>
            </>
          ) : (
            <p style={{ font: 'var(--text-body-md)', color: 'var(--color-on-surface-variant)', textAlign: 'center', padding: 'var(--space-10) 0' }}>
              Upload a curriculum PDF to extract topics and track coverage.
            </p>
          )}
        </div>

        <div className={styles.tableCard}>
          <div className={styles.tableHeader}>
            <h3 style={{ font: 'var(--text-headline-sm)', color: 'var(--color-on-surface)' }}>Recent Questions</h3>
            {recentQuestions.length > 0 && (
              <span style={{ font: 'var(--text-label-md)', color: 'var(--color-on-surface-variant)' }}>
                Latest {recentQuestions.length}
              </span>
            )}
          </div>
          <div className={styles.tableScroll}>
            <table className={styles.table}>
              <thead>
                <tr>
                  <th scope="col">Asked</th>
                  <th scope="col">Question</th>
                  <th scope="col">Scope</th>
                </tr>
              </thead>
              <tbody>
                {recentQuestions.map((row, i) => {
                  const inScope = !row.out_of_scope;
                  const truncated = row.question.length > 80;
                  return (
                    <tr key={row.id || i} className={styles.tableRow}>
                      <td className={styles.cellNowrap} style={{ color: 'var(--color-on-surface-variant)' }}>{formatTimestamp(row.timestamp)}</td>
                      <td className={styles.cellQuestion} style={{ color: 'var(--color-on-surface)' }} title={truncated ? row.question : undefined}>
                        &ldquo;{truncated ? `${row.question.slice(0, 80)}…` : row.question}&rdquo;
                      </td>
                      <td className={styles.cellNowrap}>
                        <span className={inScope ? styles.statusResolved : styles.statusPending}>
                          {inScope ? <CheckCircle size={16} /> : <Clock size={16} />}
                          {inScope ? 'In scope' : 'Out of scope'}
                        </span>
                      </td>
                    </tr>
                  );
                })}
                {recentQuestions.length === 0 && (
                  <tr>
                    <td colSpan={3} style={{ textAlign: 'center', padding: 'var(--space-10)', color: 'var(--color-on-surface-variant)', font: 'var(--text-body-md)' }}>
                      No questions yet.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      </>
    );
  }

  return (
    <AppShell navRole="faculty" activeNavKey="analytics" topBarVariant="search">
      <div className={styles.container}>
        {header}
        {content}
      </div>
    </AppShell>
  );
}
