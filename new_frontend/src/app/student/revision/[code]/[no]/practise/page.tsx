"use client";

import React, { use, useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'next/navigation';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import AppShell from '@/app/components/AppShell';
import { StudyText } from '@/app/components/Markdown';
import { Pen } from '@/app/components/Pen';
import SourceLink, { isReturning } from '@/app/components/SourceLink';
import { useToast } from '@/app/components/ToastContext';
import { Button, ButtonLink, Empty, Loading, Notice, PageHead } from '@/app/components/ui';
import { revisionApi } from '@/lib/api/revision';
import type { PracticeItem, PracticeRound } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { moduleRevisionQuery, revisionHref } from '@/lib/queries';
import { announceRewards, refreshRewards } from '@/lib/rewards';
import { usePageTitle } from '@/lib/usePageTitle';
import { useStudyTime } from '@/lib/useStudyTime';
import styles from './Practise.module.css';

type Live = Exclude<PracticeItem, { state: 'gone' }>;
type Answered = Extract<Live, { answer: string }>;
const RESULT = { right: 'Right', partly: 'Partly right', wrong: 'Not yet' };

/**
 * A round of practice (#219), one question at a time. The server keeps the answers, so a reload or another
 * device goes on in the same place, and it sends the correct answer only in reply to the student's.
 */
export default function PractisePage({ params }: { params: Promise<{ code: string; no: string }> }) {
  const { code: raw, no: rawNo } = use(params);
  const code = decodeURIComponent(raw);
  const no = Number(rawNo);
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const returning = isReturning(useSearchParams());
  const key = ['practice', code, no];
  const { data: round, error, isFetching, refetch } = useQuery({
    queryKey: key, queryFn: () => revisionApi.round(code, no), staleTime: 0, refetchOnWindowFocus: false,
  });
  usePageTitle('Practise');
  useStudyTime(round ? code : null, 'quiz');

  // The question on screen. After an answer it stays until the student goes on.
  const [at, setAt] = useState<number | null>(null);
  const items = round?.items ?? [];
  // Coming back from the notes: the question that was answered last, whose link was followed.
  const lastDone = items.findLast(i => i.state === 'done');
  const next = items.find(i => i.state === 'open' || i.state === 'answered');
  const position = at ?? (returning && lastDone ? lastDone.position : next?.position ?? null);
  const item = items.find(i => i.position === position);

  const saved = ({ round: now, rewards }: { round: PracticeRound; rewards: Parameters<typeof announceRewards>[1] }) => {
    queryClient.setQueryData(key, now);
    announceRewards(showToast, rewards);
    void queryClient.invalidateQueries({ queryKey: moduleRevisionQuery(code, no).queryKey, refetchType: 'none' });
    void refreshRewards(queryClient);
  };
  const failed = (err: unknown) => {
    showToast(getErrorMessage(err, 'Couldn’t save your answer'), 'error');
    setAt(null);
    void refetch();
  };
  const answer = useMutation({ mutationFn: (body: Parameters<typeof revisionApi.answer>[2]) => revisionApi.answer(code, no, body), onSuccess: saved, onError: failed });
  const rate = useMutation({ mutationFn: (body: Parameters<typeof revisionApi.rate>[2]) => revisionApi.rate(code, no, body), onSuccess: saved, onError: failed });
  const start = useMutation({
    mutationFn: () => revisionApi.start(code, no),
    onSuccess: now => { queryClient.setQueryData(key, now); setAt(null); },
    onError: err => showToast(getErrorMessage(err, 'Couldn’t start practising'), 'error'),
  });

  const back = { href: revisionHref(code, no), label: 'Back to the list' };
  const shell = (children: React.ReactNode) => <AppShell role="student" nav="revision" back={back}>{children}</AppShell>;
  if (error && !round) return shell(<><PageHead title="Practise" /><Notice onRetry={() => refetch()} retrying={isFetching}>{getErrorMessage(error, 'Couldn’t load the questions.')}</Notice></>);
  if (round === undefined) return shell(<><PageHead title="Practise" /><Loading label="Loading the questions" lines={6} /></>);
  if (!round || !items.length) {
    return shell(
      <><PageHead title="Practise" />
        <Empty title="You haven’t started" action={<Button variant="primary" busy={start.isPending} disabled={start.isPending} onClick={() => start.mutate()}>Start practising</Button>}>
          You get the questions that need it most, one at a time.
        </Empty>
      </>);
  }
  if (!item || item.state === 'gone') return shell(<Finished code={code} no={no} round={round} />);

  const place = items.indexOf(item);
  const busy = answer.isPending || rate.isPending;
  return shell(
    <Question
      key={`${round.round} ${item.position} ${item.version}`}
      course={code}
      item={item}
      count={`Question ${place + 1} of ${items.length}`}
      last={round.left === 0}
      busy={busy}
      onAnswer={body => { if (!busy) { setAt(item.position); answer.mutate({ round: round.round, position: item.position, version: item.version, ...body }); } }}
      onRate={body => { if (!busy) { setAt(item.position); rate.mutate({ round: round.round, position: item.position, ...body }); } }}
      onNext={() => setAt(next?.position ?? -1)}
    />);
}

function Question({ course, item, count, last, busy, onAnswer, onRate, onNext }: {
  course: string;
  item: Live;
  count: string;
  last: boolean;
  busy: boolean;
  onAnswer: (body: { choice?: number; text?: string; latency_ms: number }) => void;
  onRate: (body: { known?: boolean; points?: boolean[] }) => void;
  onNext: () => void;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  const reply = useRef<HTMLDivElement>(null);
  const shownAt = useRef(0);
  const [picked, setPicked] = useState<number | null>(null);
  const [text, setText] = useState('');
  const returning = useRef(isReturning(useSearchParams()));
  const { state } = item;
  useEffect(() => {
    shownAt.current = Date.now();
    if (!returning.current) heading.current?.focus({ preventScroll: true });
  }, []);
  // What the student has just caused to appear is read out and in view.
  const before = useRef(state);
  useEffect(() => {
    if (before.current !== state) reply.current?.focus();
    before.current = state;
  }, [state]);
  const ms = () => Math.max(0, Date.now() - shownAt.current);

  return (
    <article className={styles.question}>
      <p className={styles.count}>{count}{item.marks ? `, ${item.marks} marks` : ''}</p>
      <h1 ref={heading} tabIndex={-1}><StudyText text={item.question} /></h1>
      {item.kind === 'mcq' ? (
        <Options item={item} picked={state === 'open' ? picked : item.choice} busy={busy} onPick={i => { setPicked(i); onAnswer({ choice: i, latency_ms: ms() }); }} />
      ) : state === 'open' ? (
        <form className={styles.write} onSubmit={e => { e.preventDefault(); onAnswer({ text, latency_ms: ms() }); }}>
          <label htmlFor="my-answer">Your answer. Write it down, or say it in your head.</label>
          <textarea id="my-answer" rows={item.kind === 'card' ? 2 : 6} maxLength={4000} value={text} onChange={e => setText(e.target.value)} />
          <Button type="submit" variant="primary" size="lg" busy={busy} disabled={busy}>Compare with the answer</Button>
        </form>
      ) : (
        item.text && <div className={styles.mine}><h2>Your answer</h2><p>{item.text}</p></div>
      )}
      {state !== 'open' && (
        <div ref={reply} tabIndex={-1} className={styles.reply}>
          {item.result && (
            <p className={`${styles.result} ${item.corrected ? styles.right : ''}`}>
              <Sign result={item.result} />
              {item.corrected ? 'Right. Corrected!' : item.result === 'right' ? 'Right, but slow again. It stays on your list.' : item.kind === 'mcq' ? 'Not this time.' : `${RESULT[item.result]}. It stays on your list.`}
            </p>
          )}
          {item.answer && (
            <div className={styles.model}>
              <h2>{item.kind === 'mcq' ? 'Why' : item.kind === 'card' ? 'Answer' : 'Model answer'}</h2>
              <p><StudyText text={item.answer} /></p>
            </div>
          )}
          {state === 'answered' && (item.kind === 'card' ? (
            <fieldset className={styles.judge} disabled={busy}>
              <legend>Did you know it?</legend>
              <Button size="lg" onClick={() => onRate({ known: false })}>Still learning</Button>
              <Button size="lg" variant="primary" onClick={() => onRate({ known: true })}>Got it</Button>
            </fieldset>
          ) : <Points item={item} busy={busy} onRate={points => onRate({ points })} />)}
          {state === 'done' && item.points && (
            <ul className={styles.made}>
              {item.points.map((p, i) => (
                <li key={i}><span aria-hidden="true"><Pen mark={p.made ? 'tick' : 'cross'} /></span><span><span className="sr-only">{p.made ? 'You had this: ' : 'Missing: '}</span>{p.text}</span></li>
              ))}
            </ul>
          )}
          {state === 'done' && (
            <div className={styles.next}>
              <Button variant="primary" size="lg" onClick={onNext}>{last ? 'Finish' : 'Next question'}</Button>
              <SourceLink course={course} source={item.source} id={item.key} about={item.question} />
            </div>
          )}
        </div>
      )}
    </article>
  );
}

/** Green only for what is right as a whole. */
const Sign = ({ result }: { result: 'right' | 'partly' | 'wrong' }) =>
  <Pen mark={result === 'wrong' ? 'cross' : 'tick'} className={result === 'partly' ? styles.partly : ''} />;

function Options({ item, picked, busy, onPick }: { item: Live; picked: number | null; busy: boolean; onPick: (i: number) => void }) {
  const done = item.state !== 'open';
  return (
    <ul className={styles.options} aria-label="Answers">
      {(item.options ?? []).map((option, i) => {
        const right = item.state !== 'open' && i === item.correct_index;
        const wrong = done && i === picked && !right;
        return (
          <li key={i}>
            <button type="button" className={`${right ? styles.key : ''} ${i === picked ? styles.picked : ''}`} aria-disabled={done || busy}
              onClick={() => { if (!done && !busy) onPick(i); }}>
              <span className={styles.letter} aria-hidden="true">{String.fromCharCode(65 + i)}</span>
              <span className={styles.optionText}><StudyText text={option} /></span>
              {(right || wrong) && <span className={styles.verdict}><Pen mark={right ? 'tick' : 'cross'} />{right ? (i === picked ? 'Your answer, correct' : 'Correct answer') : 'Your answer'}</span>}
            </button>
          </li>
        );
      })}
    </ul>
  );
}

/** The student compares their answer with the marking points, the way it is marked in the test. */
function Points({ item, busy, onRate }: { item: Answered; busy: boolean; onRate: (points: boolean[]) => void }) {
  const [made, setMade] = useState(() => (item.points ?? []).map(() => false));
  const count = made.filter(Boolean).length;
  return (
    <form className={styles.points} onSubmit={e => { e.preventDefault(); onRate(made); }}>
      <fieldset disabled={busy}>
        <legend>Which of these points did you have?</legend>
        {(item.points ?? []).map((p, i) => (
          <label key={i}>
            <input type="checkbox" checked={made[i]} onChange={e => setMade(old => old.map((m, j) => (j === i ? e.target.checked : m)))} />
            <span>{p.text}</span>
          </label>
        ))}
      </fieldset>
      <Button type="submit" variant="primary" size="lg" busy={busy} disabled={busy}>{count === 0 ? 'I had none of them' : `I had ${count === made.length ? 'all of them' : `${count} of ${made.length}`}`}</Button>
    </form>
  );
}

function Finished({ code, no, round }: { code: string; no: number; round: PracticeRound }) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { heading.current?.focus({ preventScroll: true }); }, []);
  const right = round.items.filter(i => i.state === 'gone' ? i.result === 'right' : i.state === 'done' && i.corrected).length;
  const left = round.items.length - right;
  return (
    <article className={styles.question}>
      <h1 ref={heading} tabIndex={-1}>{left === 0 ? (right === 1 ? 'Corrected!' : `All ${right} corrected!`) : `${right} of ${round.items.length} corrected`}</h1>
      <ul className={styles.summary}>
        {round.items.map(i => i.state !== 'gone' && i.state !== 'open' && i.result && (
          <li key={i.position}><span aria-hidden="true"><Sign result={i.result} /></span><span><StudyText text={i.question} /><small>{i.corrected ? 'Corrected' : i.result === 'right' ? 'Right, but slow' : RESULT[i.result]}</small></span></li>
        ))}
      </ul>
      <p>{left === 0 ? 'They stay in your notebook, so you can look at them before the exam.' : left === 1 ? 'The other one stays on your list. Read the page first, then try it again.' : 'The others stay on your list. Read the page first, then try them again.'}</p>
      <div className={styles.next}><ButtonLink variant="primary" size="lg" href={revisionHref(code, no)}>Back to the list</ButtonLink></div>
    </article>
  );
}
