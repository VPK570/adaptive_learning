"use client";

import React, { use, useEffect, useState } from 'react';
import { useSearchParams } from 'next/navigation';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import AppShell from '@/app/components/AppShell';
import { Button, Empty, Loading, Notice, PageHead, Segmented } from '@/app/components/ui';
import { coursesApi } from '@/lib/api/courses';
import type { ExamName, Roadmap, RoadmapModule } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { courseHref, rememberCourse, roadmapQuery, setUrlParams } from '@/lib/queries';
import { seenKey, type Moment } from '@/lib/roadmapSeen';
import { useAuthStore } from '@/lib/store/authStore';
import { usePageTitle } from '@/lib/usePageTitle';
import Board, { Earned } from './Board';
import { testText } from './Stop';
import { useMoment } from './useMoment';
import styles from './Roadmap.module.css';

type View = ExamName | 'modules';
const VIEWS: { value: View; label: string }[] = [
  { value: 'CAT1', label: 'CAT1' }, { value: 'CAT2', label: 'CAT2' }, { value: 'FAT', label: 'FAT' }, { value: 'modules', label: 'By module' },
];
const STEP_DONE = { read: 'reading', flashcards: 'flashcards', quiz: 'quiz' };

/** The same news in words. A single step says it itself when the student comes back to its stop: that gets the focus. */
function inWords({ unit, module }: Moment, modules: RoadmapModule[], arrived: boolean): string {
  const of = modules.find(m => m.module_no === (module ?? unit?.module));
  const name = of?.module_no ? `Module ${of.module_no}` : of?.title;
  const worked = of?.units.find(u => u.id === unit?.id);
  if (module !== undefined) return `${name} is finished.`;
  if (!worked || !unit) return '';
  if (!unit.finished) return arrived ? '' : `${worked.title}: ${unit.steps.map(s => STEP_DONE[s]).join(' and ')} done.`;
  const next = unit.opened === 'test' ? ` All units of ${name} are done. Module test: ${testText(of!.test)}`
    : unit.opened ? ` “${of!.units.find(u => u.id === unit.opened)!.title}” is open now.` : '';
  return `“${worked.title}” is ${worked.skipped ? 'skipped' : 'finished'}.${next}`;
}

/** The path through a course for an exam, or module by module (#201, #226). ?unit= brings a unit into view. */
export default function RoadmapPage({ params }: { params: Promise<{ code: string }> }) {
  const { code } = use(params);
  const searchParams = useSearchParams();
  const course = useQuery({ queryKey: ['course', code], queryFn: () => coursesApi.get(code), staleTime: 60_000 });
  const { data, error, isFetching, refetch } = useQuery(roadmapQuery(code));
  // What "Done reading" has just earned. It came with the roadmap; taken out, so that it is shown once.
  const queryClient = useQueryClient();
  const [paid] = useState(() => queryClient.getQueryData<Roadmap>(roadmapQuery(code).queryKey)?.step_reward ?? null);
  useEffect(() => {
    queryClient.setQueryData<Roadmap>(roadmapQuery(code).queryKey, old => (old?.step_reward ? { ...old, step_reward: null } : old));
  }, [queryClient, code]);
  const email = useAuthStore(s => s.user?.email);
  const [moment, endMoment] = useMoment(data, email ? seenKey(email, code) : null);

  const wanted = searchParams.get('exam');
  const view = VIEWS.find(v => v.value === wanted)?.value ?? 'modules';
  const setView = (next: View) => {
    endMoment();
    setUrlParams({ exam: next === 'modules' ? null : next, unit: null });
  };
  const exam = data?.exams.find(e => e.name === view);
  const modules = exam ? data!.modules.filter(m => exam.modules.includes(m.module_no)) : data?.modules ?? [];
  const target = searchParams.get('unit');

  usePageTitle(course.data ? `${course.data.course_name} roadmap` : 'Roadmap');
  useEffect(() => { if (course.data) rememberCourse(code); }, [course.data, code]);

  const empty = !!data && (exam ? !exam.confirmed : false);
  const noUnits = modules.every(m => m.units.length === 0);
  return (
    <AppShell role="student" nav="home" back={{ href: courseHref(code), label: course.data?.course_name ?? 'Back to the course' }}>
      <PageHead title="Exam roadmap">Every stop is a unit: read it, go over it with flashcards, then take its quiz. That opens the next one.</PageHead>
      <p role="status" className="sr-only">{moment && inWords(moment, data?.modules ?? [], !!target)}</p>
      <div className={styles.views}><Segmented label="Roadmap" options={VIEWS} value={view} onChange={setView} /></div>

      {error && !data ? (
        <Notice onRetry={() => refetch()} retrying={isFetching}>{getErrorMessage(error, 'Couldn’t load the roadmap.')}</Notice>
      ) : !data ? (
        <Loading label="Loading the roadmap" lines={8} />
      ) : empty ? (
        <>
          <Earned rewards={data.rewards} />
          <Empty title={`The portions for ${exam!.name} aren’t confirmed yet`} action={<Button variant="primary" onClick={() => setView('modules')}>See the roadmap by module</Button>}>
            Your faculty hasn’t said which modules it covers. Go by module until then: everything you finish counts here too.
          </Empty>
        </>
      ) : noUnits ? (
        <>
          <Earned rewards={data.rewards} />
          <Empty title="No units here yet">Your faculty is still preparing them. You can read the notes and ask the tutor in the meantime.</Empty>
        </>
      ) : (
        <Board key={view} code={code} modules={modules} exam={exam?.name} rewards={data.rewards} target={target} paid={paid} moment={moment}
          foldKey={email ? `roadmap-folded:${email}:${code}` : null} />
      )}
    </AppShell>
  );
}
