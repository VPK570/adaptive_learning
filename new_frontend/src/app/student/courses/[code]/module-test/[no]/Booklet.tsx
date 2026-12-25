"use client";

import React, { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import Link from 'next/link';
import { Flag } from 'lucide-react';
import { StudyText } from '@/app/components/Markdown';
import Modal from '@/app/components/Modal';
import { Button, Notice } from '@/app/components/ui';
import { AnswerSaver } from '@/lib/answerSaver';
import { moduleTestApi } from '@/lib/api/moduleTest';
import type { StepReward, StudentTest, TestAnswer } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { moduleName, roadmapHref } from '@/lib/queries';
import { useOnline } from '@/lib/useOnline';
import { useStudyTime } from '@/lib/useStudyTime';
import styles from './Booklet.module.css';

type Item = NonNullable<StudentTest['items']>[number];
const NOTHING: TestAnswer = { text: '', choice: null, flagged: false };
const isAnswered = (item: Item, a: TestAnswer) => (item.type === 'mcq' ? a.choice !== null : !!a.text.trim());
const marksText = (n: number) => `${n} ${n === 1 ? 'mark' : 'marks'}`;
const list = (numbers: number[]) => (numbers.length > 1 ? `${numbers.slice(0, -1).join(', ')} and ${numbers.at(-1)}` : `${numbers[0]}`);

/** Thinking about a question needs no input for a while. After this the student has walked away. */
const IDLE_AFTER_MS = 2 * 60_000;
const INPUT = ['pointerdown', 'pointermove', 'keydown', 'wheel', 'touchstart'] as const;

/** Counts the time spent on one question: while the tab is visible and someone is there. */
function useQuestionTime(id: string | undefined, saver: AnswerSaver) {
  useEffect(() => {
    if (!id) return;
    let tick = Date.now();
    let touched = tick;
    const onInput = () => { touched = Date.now(); };
    const count = () => {
      const now = Date.now();
      // Ticks come every second. A much longer gap means a hidden tab or a sleeping computer.
      if (!document.hidden && now - tick < 5000 && now - touched < IDLE_AFTER_MS) saver.addTime(id, now - tick);
      tick = now;
    };
    const timer = setInterval(count, 1000);
    INPUT.forEach(name => window.addEventListener(name, onInput, { capture: true, passive: true }));
    return () => {
      count();
      clearInterval(timer);
      INPUT.forEach(name => window.removeEventListener(name, onInput, { capture: true }));
    };
  }, [id, saver]);
}

/** The test while it is taken: one question on the paper, and a bubble sheet to move around. Nothing else. */
export default function Booklet({ courseCode, test, onClosed }: {
  courseCode: string;
  test: StudentTest;
  onClosed: (reward: StepReward | null) => void;
}) {
  const items = test.items!;
  const [saver] = useState(() => new AnswerSaver(test.script_id!, test.answers ?? {}, edits => moduleTestApi.save(courseCode, test.module_no, edits), () => onClosed(null)));
  const { answers, conflicts, state } = useSyncExternalStore(saver.subscribe, saver.get, saver.get);
  const online = useOnline();
  // Where the student left off: the first blank question.
  const [at, setAt] = useState(() => Math.max(0, items.findIndex(i => !isAnswered(i, saver.get().answers[i.id] ?? NOTHING))));
  const [reviewing, setReviewing] = useState(false);
  const [sure, setSure] = useState(false);
  const [handing, setHanding] = useState(false);
  const [problem, setProblem] = useState('');
  const heading = useRef<HTMLHeadingElement>(null);
  const moved = useRef(false);

  useEffect(() => saver.start(), [saver]);
  useStudyTime(courseCode, 'quiz');
  const item = reviewing ? undefined : items[at];
  useQuestionTime(item?.id, saver);
  useEffect(() => {
    if (!moved.current) return;
    window.scrollTo({ top: 0 });
    heading.current?.focus({ preventScroll: true });
  }, [at, reviewing]);

  const answerOf = (i: Item) => answers[i.id] ?? NOTHING;
  const go = (index: number | 'review') => {
    moved.current = true;
    setProblem('');
    setReviewing(index === 'review');
    if (index !== 'review') setAt(index);
    void saver.flush();
  };
  const numbers = (test: (i: Item) => boolean) => items.flatMap((i, n) => (test(i) ? [n + 1] : []));
  const blank = numbers(i => !isAnswered(i, answerOf(i)));
  const flagged = numbers(i => answerOf(i).flagged);
  const clashing = numbers(i => !!conflicts[i.id]);

  const handIn = async () => {
    setHanding(true);
    setProblem('');
    try {
      const sent = saver.pending();
      const reply = await moduleTestApi.submit(courseCode, test.module_no, sent);
      if (reply.submitted) {
        saver.clear();
        onClosed(reply.step_reward);
        return;
      }
      saver.accept(sent, reply.saved);
      saver.refresh();
      setProblem('Some answers were changed in another tab. Choose which ones to keep, then hand in.');
    } catch (err) {
      setProblem(`${getErrorMessage(err, 'Couldn’t hand in the test.')} Your answers are still here. Try again.`);
    }
    setSure(false);
    setHanding(false);
  };

  return (
    <div className={styles.desk}>
      <header className={styles.bar}>
        <p className={styles.name}>{moduleName(test)}</p>
        <p className={`${styles.state} ${state === 'failed' ? styles.failed : ''}`}>
          {state === 'saved' ? 'Saved' : state === 'saving' ? 'Saving…' : 'Not saved yet'}
        </p>
        <Link href={roadmapHref(courseCode)} className={styles.leave}>Leave, go on later</Link>
      </header>

      <main className={styles.paper}>
        <div role="status">
          {(!online || state === 'failed') && (
            <Notice tone="warn">{online ? 'Your last changes couldn’t be sent.' : 'You’re offline.'} Keep writing: your answers are kept in this browser and sent as soon as it works again.</Notice>
          )}
        </div>
        {problem && <Notice>{problem}</Notice>}

        {item ? (
          <Question
            key={item.id}
            ref={heading}
            item={item}
            number={at + 1}
            of={items.length}
            answer={answerOf(item)}
            newer={conflicts[item.id]}
            onChange={patch => saver.change(item.id, patch)}
            onResolve={keep => saver.resolve(item.id, keep)}
          />
        ) : (
          <section className={styles.review} aria-labelledby="review-title">
            <h1 id="review-title" ref={heading} tabIndex={-1}>Look it over</h1>
            <p>{blank.length === 0 ? 'Every question has an answer.' : `${blank.length === 1 ? 'Question' : 'Questions'} ${list(blank)} ${blank.length === 1 ? 'is' : 'are'} still blank. A blank answer gets no marks; a guess might.`}</p>
            <ol>
              {items.map((i, n) => {
                const a = answerOf(i);
                return (
                  <li key={i.id}>
                    <button type="button" onClick={() => go(n)}>
                      <span className={styles.no}>{n + 1}.</span>
                      <span className={styles.what}><StudyText text={i.question} /></span>
                      <span className={styles.how}>
                        {conflicts[i.id] ? 'Two versions' : isAnswered(i, a) ? 'Answered' : <strong>Blank</strong>}
                        {a.flagged && <span className={styles.flagged}><Flag size={14} aria-hidden="true" />Flagged</span>}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ol>
            {clashing.length > 0 && <Notice tone="warn">{clashing.length === 1 ? 'Question' : 'Questions'} {list(clashing)} {clashing.length === 1 ? 'has' : 'have'} two versions. Open {clashing.length === 1 ? 'it' : 'them'} and choose one before you hand in.</Notice>}
          </section>
        )}

        <div className={styles.moves}>
          {reviewing ? (
            <>
              <Button onClick={() => go(items.length - 1)}>Back to the questions</Button>
              <Button variant="primary" disabled={handing || clashing.length > 0} onClick={() => setSure(true)}>Hand in</Button>
            </>
          ) : (
            <>
              <Button disabled={at === 0} onClick={() => go(at - 1)}>Previous</Button>
              {at === items.length - 1
                ? <Button variant="primary" onClick={() => go('review')}>Review answers</Button>
                : <Button variant="primary" onClick={() => go(at + 1)}>Next</Button>}
            </>
          )}
        </div>
      </main>

      <nav className={styles.sheet} aria-label="Questions">
        <ol>
          {items.map((i, n) => {
            const a = answerOf(i);
            const done = isAnswered(i, a);
            return (
              <li key={i.id}>
                <button type="button" className={`${styles.bubble} ${done ? styles.filled : ''}`} aria-current={!reviewing && n === at ? 'step' : undefined}
                  aria-label={`Question ${n + 1}, ${done ? 'answered' : 'blank'}${a.flagged ? ', flagged' : ''}`} onClick={() => go(n)}>
                  {n + 1}
                  {a.flagged && <Flag size={13} aria-hidden="true" />}
                </button>
              </li>
            );
          })}
        </ol>
        <button type="button" className={styles.all} aria-current={reviewing ? 'step' : undefined} onClick={() => go('review')}>Review and hand in</button>
      </nav>

      <Modal isOpen={sure} onClose={() => setSure(false)} title="Hand in your test?" busy={handing}
        footer={
          <>
            <Button disabled={handing} onClick={() => setSure(false)}>Keep working</Button>
            <Button variant="primary" busy={handing} disabled={handing} onClick={handIn}>Hand in</Button>
          </>
        }>
        <p>You can’t change your answers after this.</p>
        {blank.length > 0 && <p>Still blank: {blank.length === 1 ? 'question' : 'questions'} {list(blank)}.</p>}
        {flagged.length > 0 && <p>Still flagged: {flagged.length === 1 ? 'question' : 'questions'} {list(flagged)}.</p>}
      </Modal>
    </div>
  );
}

function Question({ item, number, of, answer, newer, onChange, onResolve, ref }: {
  item: Item;
  number: number;
  of: number;
  answer: TestAnswer;
  /** What another tab has saved meanwhile. */
  newer?: TestAnswer;
  onChange: (patch: Partial<TestAnswer>) => void;
  onResolve: (keep: 'mine' | 'newer') => void;
  ref: React.Ref<HTMLHeadingElement>;
}) {
  const shown = (a: TestAnswer) => (item.type === 'mcq' ? (a.choice === null ? '' : item.options?.[a.choice]) : a.text.trim()) || 'Blank';
  return (
    <section className={styles.question} aria-labelledby="question-text">
      <div className={styles.margin}>
        <p><span className="sr-only">Question </span>{number}<span className={styles.of}> of {of}</span></p>
        <p className={styles.marks}>{marksText(item.marks)}</p>
      </div>
      <div className={styles.work}>
        <h1 id="question-text" ref={ref} tabIndex={-1}><StudyText text={item.question} /></h1>
        {newer && (
          <div className={styles.clash} role="alert">
            <p>This answer was also changed in another tab or on another device. Which one do you want to hand in?</p>
            <div><p className={styles.version}>Here</p><p>{shown(answer)}</p><Button size="sm" onClick={() => onResolve('mine')}>Keep the one here</Button></div>
            <div><p className={styles.version}>There</p><p>{shown(newer)}</p><Button size="sm" onClick={() => onResolve('newer')}>Take the other one</Button></div>
          </div>
        )}
        {item.options ? (
          <fieldset className={styles.options} disabled={!!newer}>
            <legend className="sr-only">Your answer</legend>
            {item.options.map((o, i) => (
              <label key={i}>
                <input type="radio" name={item.id} checked={answer.choice === i} onChange={() => onChange({ choice: i })} />
                <span className={styles.letter} aria-hidden="true">{'ABCD'[i]}</span>
                <span><StudyText text={o} /></span>
              </label>
            ))}
            {answer.choice !== null && <Button size="sm" variant="quiet" onClick={() => onChange({ choice: null })}>Rub out</Button>}
          </fieldset>
        ) : (
          <textarea className={styles.lines} rows={item.type === 'long_answer' ? 12 : 5} maxLength={10_000} value={answer.text} readOnly={!!newer}
            aria-label="Your answer" autoComplete="off" onChange={e => onChange({ text: e.target.value })} />
        )}
        <button type="button" className={styles.flag} aria-pressed={answer.flagged} onClick={() => onChange({ flagged: !answer.flagged })}>
          <Flag size={16} aria-hidden="true" />{answer.flagged ? 'Flagged to come back to' : 'Flag to come back to'}
        </button>
      </div>
    </section>
  );
}
