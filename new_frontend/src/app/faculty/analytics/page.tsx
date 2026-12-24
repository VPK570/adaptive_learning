"use client";

import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Check, X } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import DataTable from '@/app/components/DataTable';
import DayChart from '@/app/components/DayChart';
import { useToast } from '@/app/components/ToastContext';
import { Button, ButtonLink, CoursePicker, Empty, Loading, Mark, Notice, PageHead, Segmented, Stroke, Tag } from '@/app/components/ui';
import { analyticsApi } from '@/lib/api/analytics';
import { downloadAuthenticatedFile } from '@/lib/api/client';
import { coursesApi } from '@/lib/api/courses';
import { utcDays } from '@/lib/days';
import { getErrorMessage } from '@/lib/errors';
import { markerFor, type MarkerColour } from '@/lib/markers';
import { useCourseChoice } from '@/lib/queries';
import { BLOOM_LEVELS } from '@/lib/study';
import styles from './Analytics.module.css';

function formatTimestamp(ts: string | null): string {
  if (!ts) return '—';
  const cleaned = ts.replace(/^d'|'$/g, '').replace(' ', 'T');
  const d = new Date(cleaned);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}

function weekOverWeekCaption(qpd: Record<string, number>): string | undefined {
  const keys = utcDays(14);
  const prev = keys.slice(0, 7).reduce((sum, k) => sum + (qpd[k] ?? 0), 0);
  const curr = keys.slice(7).reduce((sum, k) => sum + (qpd[k] ?? 0), 0);
  if (prev === 0) return undefined;
  const pct = Math.round(((curr - prev) / prev) * 100);
  return pct === 0 ? 'This week is level with last week' : `This week has ${Math.abs(pct)}% ${pct > 0 ? 'more' : 'fewer'} than last week`;
}

/** What the class knows, weakest topic first. Averages only, and none over fewer than a handful of students. */
function ClassMasterySection({ courseCode, colour }: { courseCode: string; colour: MarkerColour }) {
  const { data, isError, error, refetch, isFetching } = useQuery({
    queryKey: ['analytics', courseCode, 'mastery'],
    queryFn: () => analyticsApi.getClassMastery(courseCode),
    staleTime: 60_000,
  });
  const few = `Averages appear once ${data?.min_students ?? 3} students have practised a topic, so no one can be picked out.`;
  const levels = BLOOM_LEVELS.filter(b => data?.bloom_mastery[b.value] != null);
  return (
    <section aria-labelledby="class-title" className={styles.wide}>
      <h2 id="class-title" className={styles.title}>What the class knows</h2>
      {isError ? (
        <Notice onRetry={() => refetch()} retrying={isFetching}>{getErrorMessage(error, 'Couldn’t load what the class knows.')}</Notice>
      ) : !data ? (
        <Loading label="Loading what the class knows" lines={3} />
      ) : data.topics.length === 0 ? (
        <Empty>Quizzes and flashcards fill this in. {few}</Empty>
      ) : (
        <>
          <p className={styles.muted}>
            {data.practising != null && `${data.practising} of ${data.students} students have practised. `}
            Weakest topics first: those are the ones to go over in class.
          </p>
          <ul className={styles.classTopics}>
            {data.topics.map(t => (
              <li key={t.topic}>
                <span className={styles.quote}><Mark value={t.mastery} colour={colour}>{t.topic}</Mark></span>
                <span className={styles.muted}>{Math.round(t.mastery * 100)}%, {t.students} students</span>
              </li>
            ))}
          </ul>
          {levels.length > 1 && (
            <dl className={styles.levels} aria-label="By kind of question">
              {levels.map(b => <div key={b.value}><dt>{b.label}</dt><dd>{Math.round(data.bloom_mastery[b.value] * 100)}%</dd></div>)}
            </dl>
          )}
          {data.hidden_topics > 0 && (
            <p className={styles.muted}>{data.hidden_topics} more {data.hidden_topics === 1 ? 'topic is' : 'topics are'} not shown yet. {few}</p>
          )}
        </>
      )}
    </section>
  );
}

export default function FacultyAnalyticsPage() {
  const [period, setPeriod] = useState<'7D' | '30D'>('7D');
  const [downloading, setDownloading] = useState(false);
  const { showToast } = useToast();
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

  // Nothing chosen yet: open on the course students use most.
  const byActivity = [...courses].sort((a, b) => (b.total_queries ?? 0) - (a.total_queries ?? 0));
  const [courseCode, setCourse] = useCourseChoice(byActivity);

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
    if (!courseCode || downloading) return;
    setDownloading(true);
    try {
      await downloadAuthenticatedFile(`/analytics/report/${encodeURIComponent(courseCode)}?format=csv`, `questions-${courseCode}.csv`);
    } catch (err) {
      showToast(getErrorMessage(err, 'Couldn’t download the questions'), 'error');
    } finally {
      setDownloading(false);
    }
  };

  let content: React.ReactNode;
  if (coursesLoading || (analyticsLoading && !!courseCode)) {
    content = <Loading label="Loading analytics" lines={8} />;
  } else if (coursesError && courses.length === 0) {
    content = <Notice onRetry={() => refetchCourses()}>{getErrorMessage(coursesErr, 'Couldn’t load your courses.')}</Notice>;
  } else if (courses.length === 0) {
    content = (
      <Empty title="No courses yet" action={<ButtonLink variant="primary" href="/faculty/dashboard">Go to your courses</ButtonLink>}>
        Add a course and its analytics show up here.
      </Empty>
    );
  } else if (analyticsError && !analytics) {
    content = (
      <Notice onRetry={() => refetchAnalytics()} retrying={analyticsFetching}>
        {getErrorMessage(analyticsErr, `Couldn’t load analytics for ${courseCode}.`)}
      </Notice>
    );
  } else {
    const qpd: Record<string, number> = analytics?.questions_per_day || {};
    const periodDays = period === '7D' ? 7 : 30;
    const periodTotal = utcDays(periodDays).reduce((sum, key) => sum + (qpd[key] ?? 0), 0);

    // Both are syllabus topics without materials: weak_topics have been asked about, suggested_revision haven't.
    const askedGaps = analytics?.weak_topics || [];
    const quietGaps = analytics?.suggested_revision || [];
    const topQuestions = analytics?.top_questions || [];
    const recentQuestions = analytics?.recent_questions || [];
    const coverage = analytics?.topic_coverage || [];
    const covered = coverage.filter(t => t.status === 'covered').length;
    const feedback = analytics?.feedback;
    const courseLink = `/faculty/course/${encodeURIComponent(courseCode)}`;

    content = (
      <>
        <section aria-labelledby="volume-title">
          <div className={styles.head}>
            <div>
              <h2 id="volume-title" className={styles.lead}>
                {periodTotal.toLocaleString()} {periodTotal === 1 ? 'question' : 'questions'} in {periodDays} days
              </h2>
              <p className={styles.muted}>{weekOverWeekCaption(qpd)}</p>
            </div>
            <Segmented
              label="Period"
              options={[{ value: '7D', label: '7 days' }, { value: '30D', label: '30 days' }]}
              value={period}
              onChange={v => setPeriod(v)}
            />
          </div>
          {periodTotal > 0
            ? <DayChart perDay={qpd} last={periodDays} />
            : <Empty>Questions show up here as students ask the tutor.</Empty>}
        </section>

        <ClassMasterySection courseCode={courseCode} colour={markerFor(courseCode, courses.map(c => c.course_code))} />

        <div className={styles.columns}>
          <section aria-labelledby="gaps-title">
            <h2 id="gaps-title" className={styles.title}>Topics with no notes</h2>
            {askedGaps.length + quietGaps.length === 0 ? (
              <Empty>{coverage.length > 0 ? 'Every syllabus topic has notes.' : 'Upload a syllabus to see which topics are missing notes.'}</Empty>
            ) : (
              <>
                <p className={styles.muted}>The tutor can’t answer these from your materials. Start with the ones students ask about.</p>
                <ul className={styles.rows}>
                  {askedGaps.map(t => <li key={t}><span>{t}</span><Tag tone="warn">Students are asking</Tag></li>)}
                  {quietGaps.map(t => <li key={t}><span>{t}</span></li>)}
                </ul>
                <ButtonLink size="sm" variant="primary" href={courseLink}>Upload notes</ButtonLink>
              </>
            )}
          </section>

          <section aria-labelledby="top-title">
            <h2 id="top-title" className={styles.title}>Asked most often</h2>
            {topQuestions.length === 0 ? <Empty>No questions yet.</Empty> : (
              <ul className={styles.rows}>
                {topQuestions.map((q, i) => (
                  <li key={i}><span className={styles.quote}>{q.question}</span><span className={styles.muted}>{q.count} {q.count === 1 ? 'time' : 'times'}</span></li>
                ))}
              </ul>
            )}
          </section>

          <section aria-labelledby="coverage-title">
            <h2 id="coverage-title" className={styles.title}>Syllabus coverage</h2>
            {coverage.length === 0 ? <Empty>Upload a syllabus to track which topics your notes cover.</Empty> : (
              <>
                <p className={styles.muted}>Your notes cover {covered} of {coverage.length} topics.</p>
                <Stroke percent={(covered / coverage.length) * 100} label="Topics covered by your notes" colour="green" />
                <details className={styles.asTable}>
                <summary>See every topic</summary>
                <ul className={styles.rows}>
                  {coverage.map((t, i) => (
                    <li key={`${i}-${t.topic_name}`}>
                      <span className={styles.topic}>
                        {t.status === 'covered'
                          ? <Check size={18} strokeWidth={3} className={styles.yes} role="img" aria-label="Covered" />
                          : <X size={18} strokeWidth={3} className={styles.no} role="img" aria-label="Not covered" />}
                        {t.topic_name}
                      </span>
                      <span className={styles.muted}>{t.module_no != null && `Module ${t.module_no}`}</span>
                    </li>
                  ))}
                </ul>
                </details>
              </>
            )}
          </section>

          <section aria-labelledby="helpful-title">
            <h2 id="helpful-title" className={styles.title}>Were the answers helpful?</h2>
            {!feedback?.total ? <Empty>Students’ thumbs up and down show up here by topic.</Empty> : (
              <>
                <p className={styles.muted}>{feedback.percent}% helpful, from {feedback.total} {feedback.total === 1 ? 'rating' : 'ratings'}.</p>
                <Stroke percent={feedback.percent ?? 0} label="Answers rated helpful" colour="green" />
                <ul className={styles.rows}>
                  {feedback.by_topic.map(item => (
                    <li key={item.topic}><span>{item.topic}</span><span className={styles.muted}>{item.helpful} of {item.total}</span></li>
                  ))}
                </ul>
              </>
            )}
          </section>
        </div>

        <section aria-labelledby="recent-title">
          <div className={styles.head}>
            <h2 id="recent-title" className={styles.title}>Recent questions</h2>
            <Button size="sm" onClick={handleDownloadReport} busy={downloading} disabled={downloading}>Download all questions</Button>
          </div>
          <DataTable
            ariaLabel="Recent questions"
            columns={[
              { key: 'question', label: 'Question', render: (v: string) => <span className={styles.quote}>{v}</span> },
              { key: 'timestamp', label: 'Asked', render: (v: string | null) => <span className={styles.when}>{formatTimestamp(v)}</span> },
              { key: 'out_of_scope', label: 'Scope', render: (v: boolean) => (v ? <Tag tone="warn">Off topic</Tag> : <span className={styles.muted}>In the course</span>) },
            ]}
            data={recentQuestions}
            rowKey={(r: { id: string }) => r.id}
            emptyMessage="No questions yet."
          />
        </section>
      </>
    );
  }

  return (
    <AppShell role="faculty" nav="analytics">
      <PageHead title="Analytics">What students ask, and where your notes leave them stuck. Questions are anonymous.</PageHead>
      {(courses.length > 0 || coursesLoading) && <CoursePicker courses={courses} value={courseCode} onChange={setCourse} />}
      {content}
    </AppShell>
  );
}
