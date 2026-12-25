"use client";

import React, { use } from 'react';
import { useRouter } from 'next/navigation';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Hourglass, NotebookText } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import { StudyText } from '@/app/components/Markdown';
import { Pen } from '@/app/components/Pen';
import SourceLink from '@/app/components/SourceLink';
import { useToast } from '@/app/components/ToastContext';
import { Button, ButtonLink, Empty, Loading, Notice, PageHead } from '@/app/components/ui';
import { revisionApi } from '@/lib/api/revision';
import type { RevisionItem } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { moduleName, moduleRevisionQuery, revisionHref } from '@/lib/queries';
import { duration, plural } from '@/lib/study';
import { usePageTitle } from '@/lib/usePageTitle';
import { useStudyTime } from '@/lib/useStudyTime';
import styles from '../../Revision.module.css';

const ROUND = 10; // as in backend/app/revision_practice.py
const BACK = { href: '/student/revision', label: 'All modules' };

/** A module's page of the corrections notebook (#219): each mistake with a line for its correction. */
export default function ModuleRevisionPage({ params }: { params: Promise<{ code: string; no: string }> }) {
  const { code: raw, no: rawNo } = use(params);
  const code = decodeURIComponent(raw);
  const no = Number(rawNo);
  const router = useRouter();
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const { data, error, isFetching, refetch } = useQuery(moduleRevisionQuery(code, no));
  usePageTitle(data ? `Revision: ${data.title}` : 'Revision');
  useStudyTime(data ? code : null, 'reading');

  const start = useMutation({
    mutationFn: (keys?: string[]) => revisionApi.start(code, no, keys),
    onSuccess: round => {
      queryClient.setQueryData(['practice', code, no], round);
      router.push(revisionHref(code, no, 'practise'));
    },
    onError: err => {
      showToast(getErrorMessage(err, 'Couldn’t start practising'), 'error');
      void refetch();
    },
  });

  if (!data) {
    return (
      <AppShell role="student" nav="revision" back={BACK}>
        <PageHead title="Revision" />
        {error ? <Notice onRetry={() => refetch()} retrying={isFetching}>{getErrorMessage(error, 'Couldn’t load this module.')}</Notice>
          : <Loading label="Loading what to revise" lines={8} />}
      </AppShell>
    );
  }
  const open = data.items.filter(i => !i.corrected);
  const corrected = data.items.filter(i => i.corrected);
  const notes = (
    <ButtonLink size={data.items.length ? 'lg' : 'md'} href={revisionHref(code, no, 'notes')}><NotebookText size={18} aria-hidden="true" />{data.items.length ? 'Revision notes' : 'Short summary'}</ButtonLink>
  );
  const list = (items: RevisionItem[]) => (
    <ul className={styles.entries}>
      {items.map(i => <Entry key={i.key} course={code} item={i} busy={start.isPending} onPractise={() => start.mutate([i.key])} />)}
    </ul>
  );
  return (
    <AppShell role="student" nav="revision" back={BACK}>
      <PageHead title="Corrections">{moduleName(data)}</PageHead>
      {data.unmarked > 0 && (
        <Notice tone="info">
          {plural(data.unmarked, 'answer')} in your module test {data.unmarked === 1 ? 'isn’t' : 'aren’t'} marked yet. What went wrong there is added here later.
        </Notice>
      )}
      {data.items.length === 0 ? (
        <Empty title="Not a single correction" action={notes}>
          You didn’t get anything wrong in this module and weren’t slow on anything. For the exam, a short summary is enough.
        </Empty>
      ) : (
        <>
          <div className={styles.start}>
            {open.length === 0 && <p>Everything is corrected. You can still practise it again before the exam.</p>}
            <Button variant="primary" size="lg" busy={start.isPending} disabled={start.isPending} onClick={() => start.mutate(undefined)}>
              {data.round ? `Continue practising, ${data.round.left} left` : `Practise ${plural(Math.min(ROUND, open.length || corrected.length), 'question')}`}
            </Button>
            {notes}
          </div>
          <div className={styles.lists}>
            {open.length > 0 && <section aria-labelledby="open-title"><h2 id="open-title">To correct ({open.length})</h2>{list(open)}</section>}
            {corrected.length > 0 && <section aria-labelledby="done-title"><h2 id="done-title">Corrected ({corrected.length})</h2>{list(corrected)}</section>}
          </div>
        </>
      )}
    </AppShell>
  );
}

const WHERE = { flashcards: 'in the flashcards', quiz: 'in the quiz', test: 'in the module test', revision: 'while revising' };
const often = (n: number) => (n === 1 ? '' : n === 2 ? ' twice' : ` ${n} times`);

function reason({ why, missed, marks, slow_ms }: RevisionItem) {
  const places = missed.map(m => `${WHERE[m.where]}${often(m.times)}`).join(', ');
  const time = slow_ms ? `took you ${duration(Math.round(slow_ms / 1000))}, longer than usual for you` : '';
  if (why === 'slow') return <><strong>Slow.</strong> {time ? `It ${time}.` : 'It took you longer than usual.'}</>;
  return (
    <>
      <strong>{why === 'partly' ? 'Partly right' : 'Wrong'}</strong> {places}{marks && `, ${marks.got} of ${marks.of} marks`}.{time && ` It also ${time}.`}
    </>
  );
}

function Entry({ course, item, busy, onPractise }: { course: string; item: RevisionItem; busy: boolean; onPractise: () => void }) {
  return (
    <li className={styles.entry}>
      <span className={styles.sign} aria-hidden="true">{item.corrected ? <Pen mark="tick" /> : item.why === 'slow' ? <Hourglass size={20} /> : item.why === 'partly' ? <Pen mark="tick" className={styles.partly} /> : <Pen mark="cross" />}</span>
      <h3><StudyText text={item.question} /></h3>
      <p className={styles.why}>{reason(item)}</p>
      {item.said && <p className={`${styles.said} ${item.kind === 'mcq' ? styles.struck : ''}`}>You answered: <q>{item.said}</q></p>}
      {item.corrected ? (
        <div className={`${styles.correction} ${styles.fixed}`}>
          <span className={styles.label}>Corrected:</span>
          <span className={styles.pen}><StudyText text={item.answer ?? ''} /></span>
        </div>
      ) : (
        <div className={styles.correction}><span>Correction:</span><span className="sr-only">still empty</span></div>
      )}
      <div className={styles.actions}>
        <Button size="sm" disabled={busy} onClick={onPractise}>{item.corrected ? 'Practise again' : 'Practise this'}<span className="sr-only">: {item.question}</span></Button>
        <SourceLink course={course} source={item.source} id={item.key} about={item.question} />
      </div>
    </li>
  );
}
