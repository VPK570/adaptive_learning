"use client";

import React from 'react';
import Link from 'next/link';
import { useQueries, useQuery } from '@tanstack/react-query';
import { ChevronRight, Flame } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import { ButtonLink, Empty, Loading, Mark, Notice, PageHead, Stroke } from '@/app/components/ui';
import { rewardsApi } from '@/lib/api/rewards';
import type { Course, ReviewQueue } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { markerFor } from '@/lib/markers';
import { courseHref, lastCourse, practiceHref, reviewQueueQuery, useCourseChoice, useCourses, useMyStats } from '@/lib/queries';
import { useAuthStore } from '@/lib/store/authStore';
import styles from './Dashboard.module.css';

const REVIEW_COURSES = 6; // one request per course

type Task = { course: Course; topic: string; why: string; overdue: number };

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

/** Overdue reviews first (longest overdue on top), then what to learn next in each course. */
function tasksFrom(queues: { course: Course; queue?: ReviewQueue }[]): Task[] {
  const due: Task[] = [];
  const next: Task[] = [];
  for (const { course, queue } of queues) {
    if (!queue) continue;
    for (const d of queue.due) {
      const days = Math.floor(d.overdue_days);
      due.push({
        course, topic: d.topic, overdue: d.overdue_days,
        why: days >= 1 ? `You’re starting to forget this. Review was due ${plural(days, 'day')} ago.` : 'Review is due today.',
      });
    }
    const topic = queue.recommended?.topic;
    if (topic && !queue.due.some(d => d.topic === topic)) {
      next.push({ course, topic, overdue: 0, why: queue.recommended.mastery > 0 ? 'Next to strengthen.' : 'New topic you’re ready for.' });
    }
  }
  return [...due.sort((a, b) => b.overdue - a.overdue), ...next].slice(0, 3);
}

export default function StudentDashboard() {
  const user = useAuthStore(s => s.user);
  const coursesQuery = useCourses();
  const codes = (coursesQuery.data ?? []).map(c => c.course_code);
  const statsQuery = useMyStats();
  const mastery = new Map(statsQuery.data?.courses.map(c => [c.course_code, c.overall_mastery]));
  // The course used last on top, then the ones already started.
  const rank = (c: Course) => (c.course_code === lastCourse() ? 2 : (mastery.get(c.course_code) ?? 0) > 0 ? 1 : 0);
  const courses = [...(coursesQuery.data ?? [])].sort((a, b) => rank(b) - rank(a));

  const watched = courses.slice(0, REVIEW_COURSES);
  const queues = useQueries({ queries: watched.map(c => reviewQueueQuery(c.course_code)) });
  const tasks = tasksFrom(watched.map((course, i) => ({ course, queue: queues[i].data })));
  const tasksLoading = queues.some(q => q.isLoading);

  const firstName = user?.name?.split(' ')[0];

  return (
    <AppShell role="student" nav="home">
      <PageHead title={firstName ? `Welcome back, ${firstName}` : 'Welcome back'} />

      {coursesQuery.isLoading || statsQuery.isLoading ? (
        <Loading label="Loading courses" lines={6} />
      ) : coursesQuery.isError ? (
        <Notice onRetry={() => coursesQuery.refetch()} retrying={coursesQuery.isFetching}>
          {getErrorMessage(coursesQuery.error, 'Couldn’t load your courses.')}
        </Notice>
      ) : courses.length === 0 ? (
        <Empty title="You aren’t enrolled in any courses yet">
          Ask your administrator to enrol you. Your courses show up here as soon as they do.
        </Empty>
      ) : (
        <div className={styles.layout}>
          <section className={styles.courses} aria-labelledby="courses-title">
            <h2 id="courses-title" className={styles.sectionTitle}>Your courses</h2>
            {statsQuery.isError && (
              <Notice onRetry={() => statsQuery.refetch()} retrying={statsQuery.isFetching}>
                {getErrorMessage(statsQuery.error, 'Couldn’t load how much of each course you know.')}
              </Notice>
            )}
            <ul className={styles.courseList}>
              {courses.map((c, i) => {
                const known = mastery.get(c.course_code) ?? 0;
                return (
                  <li key={c.course_code}>
                    <Link href={courseHref(c.course_code)} className={styles.course}>
                      <span className={styles.courseName}>
                        {/* Keyed on arrival of the numbers so the stroke is drawn once, to its real length. */}
                        <Mark key={statsQuery.isSuccess ? 'known' : 'wait'} value={known} colour={markerFor(c.course_code, codes)} delay={i * 90}>
                          {c.course_name}
                        </Mark>
                      </span>
                      <span className={styles.known}>
                        {!statsQuery.data ? '' : known > 0 ? `${Math.round(known * 100)}% known` : 'Not started'}
                      </span>
                      {c.description && <span className={styles.courseText}>{c.description}</span>}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </section>

          <div className={styles.aside}>
            <section aria-labelledby="next-title" className={styles.next}>
              <h2 id="next-title" className={styles.sectionTitle}>Do next</h2>
              {tasks.length > 0 ? (
                <ul className={styles.tasks}>
                  {tasks.map(t => (
                    <li key={`${t.course.course_code}-${t.topic}`}>
                      <p className={styles.taskTopic}>{t.topic}</p>
                      <p className={styles.taskWhy}>{t.why}</p>
                      <ButtonLink
                        size="sm"
                        variant={t === tasks[0] ? 'primary' : 'secondary'}
                        href={practiceHref(t.course.course_code, t.topic)}
                        aria-label={`Practise ${t.topic}`}
                      >
                        Practise
                      </ButtonLink>
                    </li>
                  ))}
                </ul>
              ) : tasksLoading ? (
                <Loading label="Loading what to do next" lines={3} />
              ) : (
                <Empty action={<ButtonLink size="sm" variant="primary" href="/student/quiz">Take a quiz</ButtonLink>}>
                  Take a quiz and this list fills with the topics worth your time.
                </Empty>
              )}
            </section>
            <RewardsStrip courses={courses} />
          </div>
        </div>
      )}
    </AppShell>
  );
}

function RewardsStrip({ courses }: { courses: Course[] }) {
  const [courseCode] = useCourseChoice(courses);
  const { data, error, refetch, isFetching } = useQuery({
    queryKey: ['rewards', 'me', courseCode],
    queryFn: ({ signal }) => rewardsApi.me(courseCode, signal),
    enabled: !!courseCode,
    staleTime: 30_000,
    refetchOnWindowFocus: true,
  });
  const course = courses.find(c => c.course_code === courseCode);

  return (
    <section aria-labelledby="rewards-title" className={styles.rewards}>
      <h2 id="rewards-title" className={styles.sectionTitle}>Your rewards</h2>
      {error ? (
        <Notice onRetry={() => refetch()} retrying={isFetching}>{getErrorMessage(error, 'Couldn’t load your rewards.')}</Notice>
      ) : !data ? (
        <Loading label="Loading rewards" lines={2} />
      ) : (
        <>
          <p className={styles.streak}>
            <Flame size={22} aria-hidden="true" className={data.active_today ? styles.lit : styles.unlit} />
            <span>
              {data.streak_days > 0 ? `${data.streak_days}-day streak` : 'No streak yet'}
              {!data.active_today && (
                <span className={styles.taskWhy}>{data.streak_days > 0 ? 'Study today to keep it.' : 'Study today to start one.'}</span>
              )}
            </span>
          </p>
          <div>
            <p className={styles.levelRow}>
              <strong>Level {data.level}</strong>
              <span>{(data.xp_for_next_level - data.xp_into_level).toLocaleString()} XP to go</span>
            </p>
            <Stroke percent={data.progress * 100} label={`Progress to level ${data.level + 1}`} />
          </div>
          <Link href={`/student/rewards?course=${encodeURIComponent(courseCode)}`} className={styles.more}>
            Badges and leaderboard{course && courses.length > 1 ? ` for ${course.course_name}` : ''}
            <ChevronRight size={16} aria-hidden="true" />
          </Link>
        </>
      )}
    </section>
  );
}
