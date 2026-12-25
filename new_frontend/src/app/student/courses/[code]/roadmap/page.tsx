"use client";

import React, { use, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { BookOpen, Check, ChevronsRight, ClipboardCheck, Layers, ListChecks, Lock } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import StepReward from '@/app/components/StepReward';
import Tally from '@/app/components/Tally';
import { Button, ButtonLink, Empty, Loading, Notice, PageHead, Segmented } from '@/app/components/ui';
import { coursesApi } from '@/lib/api/courses';
import type { ExamName, Roadmap, RoadmapModule, RoadmapUnit, Step, StudentTestState, TestProgress } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { courseHref, moduleName, moduleTestHref, rememberCourse, roadmapQuery, setUrlParams, skipUnitHref, unitCardsHref, unitHref, unitQuizHref } from '@/lib/queries';
import { usePageTitle } from '@/lib/usePageTitle';
import styles from './Roadmap.module.css';

type View = ExamName | 'modules';
const VIEWS: { value: View; label: string }[] = [
  { value: 'CAT1', label: 'CAT1' }, { value: 'CAT2', label: 'CAT2' }, { value: 'FAT', label: 'FAT' }, { value: 'modules', label: 'By module' },
];
const STEPS: { key: Step; label: string; icon: typeof BookOpen }[] = [
  { key: 'read', label: 'Read', icon: BookOpen },
  { key: 'flashcards', label: 'Flashcards', icon: Layers },
  { key: 'quiz', label: 'Quiz', icon: ListChecks },
];

function stepHref(code: string, unit: RoadmapUnit, step: Step, exam?: ExamName) {
  return { read: unitHref, flashcards: unitCardsHref, quiz: unitQuizHref }[step](code, unit.id, exam);
}

/** The path through a course for an exam, or module by module (#201). ?unit= brings a unit into view. */
export default function RoadmapPage({ params }: { params: Promise<{ code: string }> }) {
  const { code } = use(params);
  const searchParams = useSearchParams();
  const course = useQuery({ queryKey: ['course', code], queryFn: () => coursesApi.get(code), staleTime: 60_000 });
  const { data, error, isFetching, refetch } = useQuery(roadmapQuery(code));
  // What "Done reading" has just earned. It came with the roadmap; taken out, so that it is shown once.
  const queryClient = useQueryClient();
  const [paid] = useState(() => queryClient.getQueryData<Roadmap>(roadmapQuery(code).queryKey)?.step_reward);
  useEffect(() => {
    queryClient.setQueryData<Roadmap>(roadmapQuery(code).queryKey, old => (old?.step_reward ? { ...old, step_reward: null } : old));
  }, [queryClient, code]);
  const wanted = searchParams.get('exam');
  const view = VIEWS.find(v => v.value === wanted)?.value ?? 'modules';
  const setView = (next: View) => setUrlParams({ exam: next === 'modules' ? null : next, unit: null });
  const exam = data?.exams.find(e => e.name === view);
  const modules = exam ? data!.modules.filter(m => exam.modules.includes(m.module_no)) : data?.modules ?? [];

  usePageTitle(course.data ? `${course.data.course_name} roadmap` : 'Roadmap');
  useEffect(() => { if (course.data) rememberCourse(code); }, [course.data, code]);

  // The step to go on with: in the unit just worked on, else the first open one.
  const target = searchParams.get('unit');
  const units = modules.flatMap(m => m.units);
  const openIn = (list: RoadmapUnit[]) => list.find(u => Object.values(u.steps).includes('open'));
  const next = openIn(units.filter(u => u.id === target)) ?? openIn(units);
  const nextStep = next && STEPS.find(s => next.steps[s.key] === 'open')!.key;

  // Coming back from a unit puts the student at what it opened.
  const nextRef = useRef<HTMLAnchorElement>(null);
  const arrived = !!data && !!target;
  useEffect(() => {
    if (!arrived) return;
    nextRef.current?.scrollIntoView({ block: 'center' });
    nextRef.current?.focus({ preventScroll: true });
  }, [arrived]);

  return (
    <AppShell role="student" nav="home" back={{ href: courseHref(code), label: course.data?.course_name ?? 'Back to the course' }}>
      <PageHead title="Exam roadmap">Read each unit, go over it with flashcards, then take its quiz. That opens the next unit.</PageHead>
      {data?.rewards && (
        <p className={styles.earned}>
          <strong>{data.rewards.xp_total.toLocaleString()} XP earned</strong>
          <span>
            {data.rewards.streak_days > 0 && <Tally count={data.rewards.streak_days} />}
            {data.rewards.streak_days > 0 ? `${data.rewards.streak_days}-day streak` : 'No streak yet'}
            {!data.rewards.active_today && (data.rewards.streak_days > 0 ? '. Study today to keep it.' : '. Study today to start one.')}
          </span>
        </p>
      )}
      <div className={styles.views}><Segmented label="Roadmap" options={VIEWS} value={view} onChange={setView} /></div>

      {error && !data ? (
        <Notice onRetry={() => refetch()} retrying={isFetching}>{getErrorMessage(error, 'Couldn’t load the roadmap.')}</Notice>
      ) : !data ? (
        <Loading label="Loading the roadmap" lines={8} />
      ) : exam && !exam.confirmed ? (
        <div className={styles.modules}>
          <Empty title={`The portions for ${exam.name} aren’t confirmed yet`} action={<Button variant="primary" onClick={() => setView('modules')}>See the roadmap by module</Button>}>
            Your faculty hasn’t said which modules it covers. Go by module until then: everything you finish counts here too.
          </Empty>
        </div>
      ) : units.length === 0 ? (
        <div className={styles.modules}>
          <Empty title="No units here yet">Your faculty is still preparing them. You can read the notes and ask the tutor in the meantime.</Empty>
        </div>
      ) : (
        <div className={styles.modules}>
          {modules.map(m => (
            <section key={m.module_no} aria-labelledby={`module-${m.module_no}`}>
              <header className={styles.moduleHead}>
                <h2 id={`module-${m.module_no}`}>{moduleName(m)}</h2>
                {m.units.length > 0 && <p>{m.percent}% done</p>}
              </header>
              {m.units.length === 0 ? <p className={styles.soon}>No units yet.</p> : (
                <ol className={styles.path}>
                  {m.units.map(unit => (
                    <li key={unit.id} className={styles.unit}>
                      <h3>{unit.title}</h3>
                      <ol className={styles.steps}>
                        {STEPS.map(({ key, label, icon: Icon }) => {
                          const state = unit.steps[key];
                          const current = unit === next && key === nextStep;
                          const inside = (
                            <>
                              <span className={styles.dot}>
                                {state === 'done' ? <Check size={24} aria-hidden="true" /> : state === 'skipped' ? <ChevronsRight size={24} aria-hidden="true" /> : state === 'locked' ? <Lock size={18} aria-hidden="true" /> : <Icon size={24} aria-hidden="true" />}
                              </span>
                              <span>{label}</span>
                              {state === 'locked' && <span className="sr-only">, locked</span>}
                            </>
                          );
                          return (
                            <li key={key} className={styles[state]}>
                              {state === 'locked'
                                ? <span className={styles.step}>{inside}</span>
                                : <Link ref={current ? nextRef : undefined} href={stepHref(code, unit, key, exam?.name)} className={styles.step} aria-label={state === 'done' || state === 'skipped' ? `${label}, ${state}` : undefined} title={state === 'done' && key === 'flashcards' ? 'See your scoreboard' : undefined} aria-current={current ? 'step' : undefined}>{inside}</Link>}
                            </li>
                          );
                        })}
                      </ol>
                      {paid && unit.id === target && <div className={styles.paid}><StepReward reward={paid} /></div>}
                      {unit.skipped && <p className={styles.aside}>Skipped: you already knew this</p>}
                      {unit.skip && (
                        <p className={styles.aside}>
                          <Link href={skipUnitHref(code, unit.id, exam?.name)} aria-label={`${unit.skip === 'started' ? 'Finish the quiz to skip' : 'I already know this'}: ${unit.title}`}>
                            {unit.skip === 'started' ? 'Finish the quiz to skip this' : 'I already know this'}
                          </Link>
                        </p>
                      )}
                    </li>
                  ))}
                  <ModuleTest code={code} module={m} />
                </ol>
              )}
            </section>
          ))}
        </div>
      )}
    </AppShell>
  );
}

const TEST: Record<TestProgress, { text: (t: StudentTestState) => string; link?: string }> = {
  locked: { text: t => (t.units_left.length === 1 ? `Locked. Finish “${t.units_left[0].title}” first.` : 'Locked. Finish every unit of this module first.') },
  making: { text: () => 'Not ready yet. It opens here once your faculty publishes it.' },
  open: { text: t => `${t.questions} questions, ${t.marks} marks. You take it once.`, link: 'Take the module test' },
  in_progress: { text: () => 'You’ve started. Your answers are saved.', link: 'Go on with the test' },
  marking: { text: () => 'Handed in. It’s being marked.', link: 'See how far it is' },
  ready: { text: t => (t.score === null ? 'Marked.' : `${t.score} out of ${t.marks}${t.unmarked ? ' so far' : ''}.`), link: 'Open your report card' },
};

/** The end of a module: its test (#213), and later its report card (#216). */
function ModuleTest({ code, module: { module_no, test } }: { code: string; module: RoadmapModule }) {
  const { text, link } = TEST[test?.state ?? 'locked'];
  return (
    <li className={styles.unit}>
      <h3>Module test</h3>
      <div className={`${link ? '' : styles.locked} ${styles.test}`}>
        <span className={styles.dot}><ClipboardCheck size={22} aria-hidden="true" /></span>
        <p>{test ? text(test) : 'Locked. Finish every unit of this module first.'}</p>
        {link && <ButtonLink size="sm" variant={test?.state === 'open' || test?.state === 'in_progress' ? 'primary' : 'secondary'} href={moduleTestHref(code, module_no)}>{link}</ButtonLink>}
      </div>
    </li>
  );
}
