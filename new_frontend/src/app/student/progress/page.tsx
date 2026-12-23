"use client";

import React from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import AppShell from '@/app/components/AppShell';
import { ButtonLink, CoursePicker, Empty, Loading, Mark, Notice, PageHead } from '@/app/components/ui';
import { analyticsApi } from '@/lib/api/analytics';
import { coursesApi } from '@/lib/api/courses';
import { getErrorMessage } from '@/lib/errors';
import { markerFor } from '@/lib/markers';
import { courseMapQuery, planAction, practiceHref, reviewQueueQuery, studyPlanQuery, useCourseChoice, useCourses, useMyStats } from '@/lib/queries';
import styles from './Progress.module.css';

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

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
  const weak = [...new Set(analytics.data?.weak_topics ?? [])];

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
                  {moduleNos.map(no => (
                    <div key={no ?? 'other'} className={styles.module}>
                      <h3 className={styles.moduleTitle}>{moduleTitle(no)}</h3>
                      <ul className={styles.topics}>
                        {topics.filter(t => t.module_no === no).map(t => (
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
                  ))}
                </>
              )}
            </section>

            <aside className={styles.aside}>
              {plan.isError ? (
                <Notice onRetry={() => plan.refetch()} retrying={plan.isFetching}>
                  {getErrorMessage(plan.error, 'Couldn’t load what to do next.')}
                </Notice>
              ) : !!plan.data?.items.length && (
                <section>
                  <h2 className={styles.sectionTitle}>Do next</h2>
                  <ul className={styles.rows}>
                    {plan.data.items.map(item => {
                      const { href, label } = planAction(code, item);
                      return (
                        <li key={item.topic}>
                          <span>{item.topic}<small className={styles.reason}>{item.reason}</small></span>
                          <ButtonLink size="sm" href={href} aria-label={`${label}: ${item.topic}`}>{label}</ButtonLink>
                        </li>
                      );
                    })}
                  </ul>
                </section>
              )}
              {analytics.isError ? (
                <Notice onRetry={() => analytics.refetch()} retrying={analytics.isFetching}>
                  {getErrorMessage(analytics.error, 'Couldn’t load your weak topics.')}
                </Notice>
              ) : analytics.isLoading ? (
                <Loading label="Loading weak topics" lines={3} />
              ) : (
                <>
                  <section>
                    <h2 className={styles.sectionTitle}>Weak topics</h2>
                    {weak.length === 0 ? (
                      <Empty action={<ButtonLink size="sm" href={`/student/quiz?course=${encodeURIComponent(code)}`}>Take a quiz</ButtonLink>}>
                        None found yet. Quizzes show where you slip.
                      </Empty>
                    ) : (
                      <ul className={styles.rows}>
                        {weak.map(t => (
                          <li key={t}>
                            <span>{t}</span>
                            <ButtonLink size="sm" href={practiceHref(code, t)} aria-label={`Practise ${t}`}>Practise</ButtonLink>
                          </li>
                        ))}
                      </ul>
                    )}
                  </section>
                </>
              )}
            </aside>
          </div>
        </>
      )}
    </AppShell>
  );
}
