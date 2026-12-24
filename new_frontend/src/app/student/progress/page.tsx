"use client";

import React from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import ActivityGrid from '@/app/components/ActivityGrid';
import AppShell from '@/app/components/AppShell';
import { ButtonLink, CoursePicker, Empty, Loading, Mark, Notice, PageHead, Stroke } from '@/app/components/ui';
import { analyticsApi } from '@/lib/api/analytics';
import { coursesApi } from '@/lib/api/courses';
import type { PlanItem } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { markerFor } from '@/lib/markers';
import { courseMapQuery, planAction, practiceHref, reviewQueueQuery, studyPlanQuery, useCourseChoice, useCourses, useMyStats } from '@/lib/queries';
import { BLOOM_LEVELS } from '@/lib/study';
import styles from './Progress.module.css';

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

const FIRST_STEPS = 4;

function PlanRow({ code, item }: { code: string; item: PlanItem }) {
  const { href, label } = planAction(code, item);
  return (
    <li>
      <span>{item.topic}<small className={styles.reason}>{item.reason}</small></span>
      <ButtonLink size="sm" href={href} aria-label={`${label}: ${item.topic}`}>{label}</ButtonLink>
    </li>
  );
}

/** The syllabus as a page of notes: each topic highlighted as far as the student knows it. */
export default function ProgressPage() {
  const coursesQuery = useCourses();
  const courses = coursesQuery.data ?? [];
  const [code, setCode] = useCourseChoice(courses);
  const stats = useMyStats().data;

  const map = useQuery({ ...courseMapQuery(code), enabled: !!code });
  const curriculum = useQuery({
    queryKey: ['curriculum', code],
    queryFn: () => coursesApi.getCurriculum(code),
    enabled: !!code,
    staleTime: 300_000,
  });
  const plan = useQuery({ ...studyPlanQuery(code), enabled: !!code });
  const review = useQuery({ ...reviewQueueQuery(code), enabled: !!code });
  const analytics = useQuery({
    queryKey: ['analytics', code],
    queryFn: ({ signal }) => analyticsApi.getMy(code, signal),
    enabled: !!code,
    staleTime: 30_000,
  });

  const colour = markerFor(code, courses.map(c => c.course_code));
  const due = new Set(review.data?.due.map(d => d.topic));
  const topics = map.data?.topics ?? [];
  const moduleNos = [...new Set(topics.map(t => t.module_no))].sort((a, b) => (a ?? 999) - (b ?? 999));
  const moduleTitle = (no: number | null) =>
    curriculum.data?.modules.find(m => m.module_no === no)?.title ?? (no === null ? 'Other topics' : `Module ${no}`);
  const mastered = topics.filter(t => t.status === 'mastered').length;
  const levels = analytics.data?.bloom_mastery ?? {};

  return (
    <AppShell role="student" nav="progress">
      <PageHead title="Progress">
        {stats ? `You’ve studied on ${plural(stats.active_days, 'day')} and taken ${stats.total_quizzes} ${stats.total_quizzes === 1 ? 'quiz' : 'quizzes'}.` : ' '}
      </PageHead>

      {coursesQuery.isError ? (
        <Notice onRetry={() => coursesQuery.refetch()} retrying={coursesQuery.isFetching}>
          {getErrorMessage(coursesQuery.error, 'Couldn’t load your courses.')}
        </Notice>
      ) : coursesQuery.isSuccess && courses.length === 0 ? (
        <Empty title="You aren’t enrolled in any courses yet">
          Ask your administrator to enrol you, then your progress shows up here.
        </Empty>
      ) : (
        <>
          <CoursePicker courses={courses} value={code} onChange={setCode} />

          <div className={styles.layout}>
            <section aria-labelledby="map-title">
              <h2 id="map-title" className={styles.sectionTitle}>
                {map.data && topics.length > 0
                  ? `You know ${Math.round(map.data.overall_mastery * 100)}% of what you’ve practised`
                  : 'What you know'}
              </h2>
              {map.isError ? (
                <Notice onRetry={() => map.refetch()} retrying={map.isFetching}>
                  {getErrorMessage(map.error, 'Couldn’t load your topics.')}
                </Notice>
              ) : !map.data ? (
                <Loading label="Loading topics" lines={7} />
              ) : topics.length === 0 ? (
                <Empty>This course has no syllabus yet. Topics show up here once your faculty adds one.</Empty>
              ) : (
                <>
                  <p className={styles.key}>
                    {mastered > 0 && `${mastered} of ${topics.length} topics mastered. `}
                    The highlighter shows how much of each topic you know. Pick one to practise it.
                  </p>
                  {moduleNos.map(no => {
                    const own = topics.filter(t => t.module_no === no);
                    const done = own.filter(t => t.status === 'mastered').length;
                    return (
                    <div key={no ?? 'other'} className={styles.module}>
                      <h3 className={styles.moduleTitle}>
                        {moduleTitle(no)}
                        <span>{own.every(t => t.status === 'not_started') ? 'Not started' : `${done} of ${own.length} mastered`}</span>
                      </h3>
                      <ul className={styles.topics}>
                        {own.map(t => (
                          <li key={t.topic_id}>
                            <Link href={practiceHref(code, t.topic_name)} className={styles.topic}>
                              <Mark value={t.mastery_score} colour={colour}>{t.topic_name}</Mark>
                              <span className={styles.pct}>
                                {t.attempts > 0 || t.mastery_score > 0 ? `${Math.round(t.mastery_score * 100)}%` : 'New'}
                                {due.has(t.topic_id) && <strong>, review due</strong>}
                              </span>
                            </Link>
                          </li>
                        ))}
                      </ul>
                    </div>
                    );
                  })}
                </>
              )}
            </section>

            <aside className={styles.aside}>
              {plan.isError ? (
                <Notice onRetry={() => plan.refetch()} retrying={plan.isFetching}>
                  {getErrorMessage(plan.error, 'Couldn’t load what to do next.')}
                </Notice>
              ) : plan.data ? (
                <section aria-labelledby="next-title">
                  <h2 id="next-title" className={styles.sectionTitle}>Do next</h2>
                  {plan.data.items.length === 0 ? (
                    <Empty action={<ButtonLink size="sm" href={`/student/quiz?course=${encodeURIComponent(code)}`}>Take a quiz</ButtonLink>}>
                      You’re up to date. A quiz keeps it that way.
                    </Empty>
                  ) : (
                    <>
                      <ul className={styles.rows}>{plan.data.items.slice(0, FIRST_STEPS).map(item => <PlanRow key={item.topic} code={code} item={item} />)}</ul>
                      {plan.data.items.length > FIRST_STEPS && (
                        <details className={styles.more}>
                          <summary>{plan.data.items.length - FIRST_STEPS} more</summary>
                          <ul className={styles.rows}>{plan.data.items.slice(FIRST_STEPS).map(item => <PlanRow key={item.topic} code={code} item={item} />)}</ul>
                        </details>
                      )}
                    </>
                  )}
                </section>
              ) : <Loading label="Loading what to do next" lines={4} />}

              <section aria-labelledby="levels-title">
                <h2 id="levels-title" className={styles.sectionTitle}>By kind of question</h2>
                {analytics.isError ? (
                  <Notice onRetry={() => analytics.refetch()} retrying={analytics.isFetching}>
                    {getErrorMessage(analytics.error, 'Couldn’t load this.')}
                  </Notice>
                ) : !analytics.data ? (
                  <Loading label="Loading kinds of question" lines={3} />
                ) : Object.keys(levels).length === 0 ? (
                  <Empty>Take a quiz to see whether remembering, applying or analysing is your strong side.</Empty>
                ) : (
                  <ul className={styles.levels}>
                    {BLOOM_LEVELS.map(b => {
                      const known = levels[b.value];
                      return (
                        <li key={b.value}>
                          <Link href={`/student/quiz?course=${encodeURIComponent(code)}&level=${b.value}`} title={`Practise “${b.label}” questions`}>{b.label}</Link>
                          <Stroke percent={(known ?? 0) * 100} label={`${b.label} questions`} colour={colour} />
                          <span className={styles.pct}>{known == null ? 'New' : `${Math.round(known * 100)}%`}</span>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </section>

              {stats && (
                <section aria-labelledby="activity-title">
                  <h2 id="activity-title" className={styles.sectionTitle}>When you studied</h2>
                  <p className={styles.reason}>All your courses together.</p>
                  <ActivityGrid activity={stats.activity ?? []} />
                </section>
              )}
            </aside>
          </div>
        </>
      )}
    </AppShell>
  );
}
