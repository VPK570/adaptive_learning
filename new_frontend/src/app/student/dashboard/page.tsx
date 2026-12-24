"use client";

import React, { useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useQueries, useQuery } from '@tanstack/react-query';
import { ArrowUp, ChevronRight, Flame } from 'lucide-react';
import { WeekStrip } from '@/app/components/ActivityGrid';
import AppShell from '@/app/components/AppShell';
import { CourseIcon } from '@/app/components/CourseIcon';
import { ButtonLink, Empty, Loading, Mark, Notice, PageHead, Stroke } from '@/app/components/ui';
import { quizApi } from '@/lib/api/quiz';
import { rewardsApi } from '@/lib/api/rewards';
import type { Course, PlanItem, StudentStats, StudyPlan } from '@/lib/api/types';
import { utcDay } from '@/lib/days';
import { getErrorMessage } from '@/lib/errors';
import { markerFor } from '@/lib/markers';
import { courseHref, lastCourse, planAction, studyPlanQuery, useCourseChoice, useCourses, useMyStats } from '@/lib/queries';
import { useAuthStore } from '@/lib/store/authStore';
import { askHref, MAX_QUESTION_LENGTH } from '@/lib/study';
import styles from './Dashboard.module.css';

const REVIEW_COURSES = 6; // one request per course

type Task = PlanItem & { course: Course };

/** Overdue reviews of every course first (longest overdue on top), then each course's next steps in turn. */
function tasksFrom(plans: { course: Course; plan?: StudyPlan }[]): Task[] {
  const all = plans.map(({ course, plan }) => (plan?.items ?? []).map(item => ({ ...item, course })));
  const reviews = all.flat().filter(t => t.type === 'review').sort((a, b) => (b.overdue_days ?? 0) - (a.overdue_days ?? 0));
  const rest = all.map(items => items.filter(t => t.type !== 'review'));
  const inTurn = [0, 1, 2].flatMap(i => rest.map(items => items[i]).filter(t => !!t));
  // Two reviews at most while there is something else to do: three in a row read like a backlog.
  return [...reviews.slice(0, 2), ...inTurn, ...reviews.slice(2)].slice(0, 3);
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
  const plans = useQueries({ queries: watched.map(c => studyPlanQuery(c.course_code)) });
  const tasks = tasksFrom(watched.map((course, i) => ({ course, plan: plans[i].data })));
  // A quiz left half way in the course used last.
  const { data: openQuiz } = useQuery({
    queryKey: ['quiz-open', courses[0]?.course_code],
    queryFn: () => quizApi.latestOpen(courses[0].course_code),
    enabled: courses.length > 0,
    staleTime: 10_000,
  });
  const tasksLoading = plans.some(q => q.isLoading);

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
        <>
        <QuickAsk courses={courses} />
        <div className={styles.layout}>
          <section aria-labelledby="courses-title">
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
                        <CourseIcon icon={c.icon} className={styles.courseIcon} />
                        {/* Keyed on arrival of the numbers so the stroke is drawn once, to its real length. */}
                        <Mark key={statsQuery.isSuccess ? 'known' : 'wait'} value={known} colour={markerFor(c.course_code, codes)} delay={i * 90}>
                          {c.course_name}
                        </Mark>
                      </span>
                      <span className={styles.known}>
                        {!statsQuery.data ? '' : known > 0 ? `${Math.round(known * 100)}% known` : 'Not started'}
                      </span>
                      <span className={styles.faculty}>{c.owner_name ? `Taught by ${c.owner_name}` : 'No faculty yet'}</span>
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
              {openQuiz && (
                <div className={styles.unfinished}>
                  <p className={styles.taskTopic}>{openQuiz.topic}</p>
                  <p className={styles.taskWhy}>Unfinished quiz, {openQuiz.answered} of {openQuiz.total} answered.</p>
                  <ButtonLink
                    size="sm"
                    variant="primary"
                    href={`/student/quiz?course=${encodeURIComponent(openQuiz.course_code)}&quiz=${encodeURIComponent(openQuiz.quiz_id)}`}
                  >
                    Continue quiz
                  </ButtonLink>
                </div>
              )}
              {tasks.length > 0 ? (
                <ul className={styles.tasks}>
                  {tasks.map(t => (
                    <li key={`${t.course.course_code}-${t.topic}`}>
                      <p className={styles.taskTopic}>{t.topic}</p>
                      <p className={styles.taskWhy}>{t.reason}{courses.length > 1 && <span className={styles.taskCourse}>{t.course.course_name}</span>}</p>
                      <ButtonLink
                        size="sm"
                        variant={t === tasks[0] && !openQuiz ? 'primary' : 'secondary'}
                        href={planAction(t.course.course_code, t).href}
                        aria-label={`${planAction(t.course.course_code, t).label}: ${t.topic}`}
                      >
                        {planAction(t.course.course_code, t).label}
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
            {statsQuery.data?.activity && <ThisWeek stats={statsQuery.data} />}
            <RewardsStrip courses={courses} />
          </div>
        </div>
        </>
      )}
    </AppShell>
  );
}

/** Hands a question to a course's tutor; it is sent from there. */
function QuickAsk({ courses }: { courses: Course[] }) {
  const router = useRouter();
  const [question, setQuestion] = useState('');
  const [picked, setPicked] = useState('');
  const code = picked || courses[0].course_code;
  return (
    <form
      className={styles.ask}
      aria-label="Ask the tutor"
      onSubmit={e => {
        e.preventDefault();
        router.push(question.trim() ? askHref(code, question.trim()) : courseHref(code));
      }}
    >
      <input
        type="text"
        value={question}
        onChange={e => setQuestion(e.target.value)}
        maxLength={MAX_QUESTION_LENGTH}
        placeholder="What are you stuck on?"
        aria-label="Your question"
      />
      {courses.length > 1 && (
        <select aria-label="Course to ask about" value={code} onChange={e => setPicked(e.target.value)}>
          {courses.map(c => <option key={c.course_code} value={c.course_code}>{c.course_name}</option>)}
        </select>
      )}
      <button type="submit" aria-label="Ask the tutor" title="Ask the tutor"><ArrowUp size={21} aria-hidden="true" /></button>
    </form>
  );
}

/** Studying in any course counts here; the streak that earns XP is kept per course, on the rewards page. */
function ThisWeek({ stats }: { stats: StudentStats }) {
  const today = stats.activity.some(a => a.day === utcDay());
  return (
    <section aria-labelledby="week-title" className={styles.rewards}>
      <h2 id="week-title" className={styles.sectionTitle}>This week</h2>
      <WeekStrip activity={stats.activity} />
      <p className={styles.streak}>
        <Flame size={22} aria-hidden="true" className={today ? styles.lit : styles.unlit} />
        <span>
          {stats.current_streak > 0 ? `${stats.current_streak}-day streak` : 'No streak yet'}
          {!today && (
            <span className={styles.taskWhy}>{stats.current_streak > 0 ? 'Study today to keep it.' : 'Study today to start one.'}</span>
          )}
        </span>
      </p>
    </section>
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
