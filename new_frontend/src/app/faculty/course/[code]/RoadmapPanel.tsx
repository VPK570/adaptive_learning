"use client";

import React, { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import Modal from '@/app/components/Modal';
import { useToast } from '@/app/components/ToastContext';
import { Button, Empty, Loading, Notice, Tag } from '@/app/components/ui';
import { roadmapApi } from '@/lib/api/roadmap';
import type { CourseUnits, Exam, Exams } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { moduleName } from '@/lib/queries';
import ModuleUnits from './ModuleUnits';
import ReportedItems from './ReportedItems';
import styles from './RoadmapPanel.module.css';

/** What students work through for an exam: which modules it covers (#199), and the units they are made of (#198). */
export default function RoadmapPanel({ courseCode }: { courseCode: string }) {
  return (
    <div className={styles.panel}>
      <ReportedItems courseCode={courseCode} />
      <ExamPortions courseCode={courseCode} />
      <Units courseCode={courseCode} />
    </div>
  );
}

function ExamPortions({ courseCode }: { courseCode: string }) {
  const { data, error, isFetching, refetch } = useQuery({
    queryKey: ['exams', courseCode], queryFn: () => roadmapApi.exams(courseCode), staleTime: 30_000,
  });
  return (
    <section aria-labelledby="exams-title">
      <h2 id="exams-title" className={styles.title}>Exam portions</h2>
      <p className={styles.hint}>Until you confirm an exam, students see that its portions aren’t confirmed and use the roadmap by module. You can change portions later; nobody loses progress.</p>
      {error && !data ? (
        <Notice onRetry={() => refetch()} retrying={isFetching}>{getErrorMessage(error, 'Couldn’t load the exams.')}</Notice>
      ) : !data ? (
        <Loading label="Loading the exams" lines={3} />
      ) : data.modules.length === 0 ? (
        <Empty>Approve a syllabus first. Its modules can then be picked here.</Empty>
      ) : (
        <div className={styles.exams}>
          {data.exams.map(exam => (
            // Starts over from what was saved once a save comes back.
            <ExamCard key={`${exam.name} ${exam.modules} ${exam.confirmed}`} courseCode={courseCode} exam={exam} modules={data.modules} />
          ))}
        </div>
      )}
    </section>
  );
}

function ExamCard({ courseCode, exam, modules }: { courseCode: string; exam: Exam; modules: Exams['modules'] }) {
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const [picked, setPicked] = useState(exam.modules);
  const changed = picked.length !== exam.modules.length || picked.some(m => !exam.modules.includes(m));
  const save = useMutation({
    mutationFn: (confirmed: boolean) => roadmapApi.saveExam(courseCode, exam.name, picked, confirmed),
    onSuccess: (exams, confirmed) => {
      queryClient.setQueryData(['exams', courseCode], exams);
      showToast(confirmed ? `${exam.name} portions confirmed` : `${exam.name} saved, not confirmed`, 'success');
    },
    onError: err => showToast(getErrorMessage(err, 'Couldn’t save the portions'), 'error'),
  });
  const toggle = (no: number) => setPicked(p => (p.includes(no) ? p.filter(m => m !== no) : [...p, no]));

  return (
    <fieldset className={styles.exam} disabled={save.isPending}>
      <legend>{exam.name}</legend>
      <p>{exam.confirmed ? <Tag tone="good">Confirmed</Tag> : <Tag tone="warn">Not confirmed</Tag>}</p>
      {modules.map(m => (
        <label key={m.module_no} className={styles.check}>
          <input type="checkbox" checked={picked.includes(m.module_no)} onChange={() => toggle(m.module_no)} />
          {moduleName(m)}
        </label>
      ))}
      <div className={styles.row}>
        {exam.confirmed ? (
          <>
            <Button size="sm" variant="primary" disabled={!changed || !picked.length} onClick={() => save.mutate(true)}>Save changes</Button>
            <Button size="sm" variant="quiet" onClick={() => save.mutate(false)}>Mark as not confirmed</Button>
          </>
        ) : (
          <>
            <Button size="sm" variant="primary" disabled={!picked.length} onClick={() => save.mutate(true)}>Confirm portions</Button>
            <Button size="sm" variant="quiet" disabled={!changed} onClick={() => save.mutate(false)}>Save for later</Button>
          </>
        )}
      </div>
    </fieldset>
  );
}

function Units({ courseCode }: { courseCode: string }) {
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const [confirming, setConfirming] = useState(false);
  // Editors start over after a new split.
  const [round, setRound] = useState(0);
  const { data, error, isFetching, refetch } = useQuery({
    queryKey: ['units', courseCode], queryFn: () => roadmapApi.units(courseCode), staleTime: 30_000,
    refetchOnWindowFocus: false, // not under someone's edits
    refetchInterval: q => (q.state.data?.modules.some(m => m.test?.status === 'making' || m.units.some(u => u.content.status === 'making')) ? 10_000 : false),
  });
  const show = (units: CourseUnits) => queryClient.setQueryData(['units', courseCode], units);
  const split = useMutation({
    mutationFn: () => roadmapApi.split(courseCode),
    onSuccess: units => {
      show(units);
      setRound(r => r + 1);
      const drafts = units.modules.flatMap(m => m.units).filter(u => u.status === 'draft').length;
      showToast(drafts ? `${drafts} draft ${drafts === 1 ? 'unit' : 'units'} to check` : 'No topics left to put in units', 'success');
    },
    onError: err => showToast(getErrorMessage(err, 'Couldn’t make the units'), 'error'),
    onSettled: () => setConfirming(false),
  });
  const units = data?.modules.flatMap(m => m.units) ?? [];

  return (
    <section aria-labelledby="units-title">
      <div className={styles.head}>
        <h2 id="units-title" className={styles.title}>Units</h2>
        {!!data?.modules.length && (
          <Button size="sm" variant={units.length ? 'secondary' : 'primary'} busy={split.isPending} disabled={split.isPending}
            onClick={() => (units.length ? setConfirming(true) : split.mutate())}>
            {units.length ? 'Split again' : 'Split into units'}
          </Button>
        )}
      </div>
      <p className={styles.hint}>Small parts of a module, each with its own pages, flashcards and quiz. Students see a unit once you publish its module.</p>
      {error && !data ? (
        <Notice onRetry={() => refetch()} retrying={isFetching}>{getErrorMessage(error, 'Couldn’t load the units.')}</Notice>
      ) : !data ? (
        <Loading label="Loading the units" lines={6} />
      ) : data.modules.length === 0 ? (
        <Empty>Approve a syllabus first. Units are made from its modules and topics, and from your notes.</Empty>
      ) : (
        data.modules.map(m => <ModuleUnits key={`${round} ${m.module_no}`} courseCode={courseCode} module={m} course={data} onSaved={show} />)
      )}
      <Modal
        isOpen={confirming}
        onClose={() => setConfirming(false)}
        title="Split into units again?"
        busy={split.isPending}
        footer={
          <>
            <Button onClick={() => setConfirming(false)} disabled={split.isPending}>Cancel</Button>
            <Button variant="primary" busy={split.isPending} disabled={split.isPending} onClick={() => split.mutate()}>Split again</Button>
          </>
        }
      >
        <p>Draft units are made again from the syllabus and the notes, so your changes to drafts are lost. Published units stay as they are.</p>
      </Modal>
    </section>
  );
}
