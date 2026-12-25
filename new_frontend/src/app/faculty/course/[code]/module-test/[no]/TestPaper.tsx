"use client";

import React, { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus, Trash2 } from 'lucide-react';
import ConfirmDialog from '@/app/components/ConfirmDialog';
import { StudyText } from '@/app/components/Markdown';
import { useToast } from '@/app/components/ToastContext';
import { Button, Empty, Loading, Notice, Tag } from '@/app/components/ui';
import { moduleTestApi } from '@/lib/api/moduleTest';
import type { TestQuestion, TestQuestionEdit, TestPaper as Paper, TestQuestionType } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { moduleName } from '@/lib/queries';
import styles from './TestPaper.module.css';

const SECTIONS: { type: TestQuestionType; title: string }[] = [
  { type: 'mcq', title: 'Multiple choice' },
  { type: 'short_answer', title: 'Short answers' },
  { type: 'long_answer', title: 'Long answers' },
];
const marksText = (n: number) => `${n} ${n === 1 ? 'mark' : 'marks'}`;
const editOf = ({ question, answer, options, correct_index, points }: TestQuestion): TestQuestionEdit => ({ question, answer, options, correct_index, points });
type Sure = { kind: 'again' | 'cancel' | 'key'; question?: TestQuestion; index?: number };

/** The question paper with its key, as a proof to correct. */
export default function TestPaper({ courseCode, moduleNo }: { courseCode: string; moduleNo: number }) {
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const queryKey = ['test-paper', courseCode, moduleNo];
  const { data, error, isFetching, refetch } = useQuery({
    queryKey,
    queryFn: () => moduleTestApi.paper(courseCode, moduleNo),
    refetchOnWindowFocus: false,
    refetchInterval: q => (q.state.data?.status === 'making' ? 5000 : false),
  });
  const [editing, setEditing] = useState<{ id: string; values: TestQuestionEdit } | null>(null);
  const [sure, setSure] = useState<Sure | null>(null);
  const [keyFor, setKeyFor] = useState<string | null>(null);

  const change = useMutation({
    mutationFn: ({ run }: { id: string; run: () => Promise<Paper>; done: string }) => run(),
    onSuccess: (paper, { done }) => {
      queryClient.setQueryData(queryKey, paper);
      setEditing(null);
      setSure(null);
      setKeyFor(null);
      showToast(done, 'success');
      void queryClient.invalidateQueries({ queryKey: ['units', courseCode] });
    },
    onError: err => {
      setSure(null);
      showToast(getErrorMessage(err, 'Couldn’t save the change'), 'error');
    },
  });
  const busy = change.isPending;

  if (error && !data) return <Notice onRetry={() => refetch()} retrying={isFetching}>{getErrorMessage(error, 'Couldn’t load the test.')}</Notice>;
  if (!data) return <Loading label="Loading the test" lines={10} />;

  const make = () => change.mutate({ id: 'all', run: () => moduleTestApi.make(courseCode, moduleNo), done: 'Making the test' });
  const publish = (on: boolean) => change.mutate({ id: 'all', run: () => moduleTestApi.publish(courseCode, moduleNo, on), done: on ? 'The test is published' : 'Students can’t open the test any more' });
  const ready = data.status === 'ready';
  const canEdit = ready && !data.locked;

  if (!data.items.length) {
    if (data.status === 'making') return <Notice tone="info">The test is being written from your notes. This takes a few minutes; you can close the page.</Notice>;
    if (data.status === 'failed') return <Notice onRetry={make} retrying={busy}>{data.error || 'The test couldn’t be made.'}</Notice>;
    return data.units ? (
      <Empty title="No test yet" action={<Button variant="primary" busy={busy} disabled={busy} onClick={make}>Make the test</Button>}>
        It is written from the notes of the {data.units === 1 ? 'unit' : `${data.units} units`} in this module. Students see it once you have read it and published it.
      </Empty>
    ) : <Empty title="No units yet">Publish the units of this module first. The test is made from them.</Empty>;
  }

  const row = (q: TestQuestion) => {
    const number = data.items.indexOf(q) + 1;
    const name = `question ${number}: ${q.question}`;
    const mine = busy && change.variables?.id === q.id;
    if (editing?.id === q.id) {
      return (
        <li key={q.id} className={styles.question}>
          <span className={styles.number}>{number}.</span>
          <QuestionForm type={q.type} values={editing.values} busy={mine} disabled={busy} onChange={values => setEditing({ id: q.id, values })} onCancel={() => setEditing(null)}
            onSave={() => change.mutate({ id: q.id, run: () => moduleTestApi.edit(courseCode, moduleNo, q.id, editing.values), done: 'Saved' })} />
        </li>
      );
    }
    return (
      <li key={q.id} className={`${styles.question} ${q.cancelled ? styles.cancelled : ''}`}>
        <span className={styles.number}>{number}.</span>
        <div className={styles.body}>
          {q.cancelled && <p><Tag tone="bad">Cancelled, counts for nobody</Tag></p>}
          <div className={styles.text}><StudyText text={q.question} /></div>
          {q.options && keyFor === q.id ? (
            <fieldset className={styles.key} disabled={busy}>
              <legend>Which option is correct?</legend>
              {q.options.map((o, i) => (
                <Button key={i} size="sm" disabled={i === q.correct_index} onClick={() => setSure({ kind: 'key', question: q, index: i })}><StudyText text={o} />{i === q.correct_index && ' (the key now)'}</Button>
              ))}
              <Button size="sm" variant="quiet" onClick={() => setKeyFor(null)}>Leave it</Button>
            </fieldset>
          ) : q.options && (
            <ol className={styles.options}>
              {q.options.map((o, i) => <li key={i} className={i === q.correct_index ? styles.right : undefined}><StudyText text={o} />{i === q.correct_index && <span className="sr-only"> (correct)</span>}</li>)}
            </ol>
          )}
          {q.answer && (
            <div className={styles.answer}>
              <p className={styles.label}>{q.options ? 'Why it is correct' : 'Model answer'}</p>
              <StudyText text={q.answer} />
            </div>
          )}
          {q.points && (
            <div className={styles.answer}>
              <p className={styles.label}>Marks are given for</p>
              <ul className={styles.points}>
                {q.points.map((p, i) => <li key={i}><StudyText text={p.text} /> <span className={styles.worth}>{marksText(p.marks)}</span></li>)}
              </ul>
            </div>
          )}
          <p className={styles.where}>{q.unit === q.topic ? q.topic : `${q.unit ?? 'A unit that is gone'}, ${q.topic}`}. {q.source.document}, page {q.source.page}{q.edited && ' (edited)'}</p>
          {canEdit && (
            <div className={styles.actions}>
              <Button size="sm" disabled={busy} aria-label={`Edit ${name}`} onClick={() => setEditing({ id: q.id, values: editOf(q) })}>Edit</Button>
              <Button size="sm" variant="quiet" busy={mine} disabled={busy} aria-label={`Replace ${name}`}
                onClick={() => change.mutate({ id: q.id, run: () => moduleTestApi.remake(courseCode, moduleNo, q.id), done: 'Replaced with a new one' })}>Replace</Button>
              <Button size="sm" variant="quiet" disabled={busy} aria-label={`Delete ${name}`}
                onClick={() => change.mutate({ id: q.id, run: () => moduleTestApi.remove(courseCode, moduleNo, q.id), done: 'Deleted' })}>Delete</Button>
            </div>
          )}
          {data.locked && !q.cancelled && (
            <div className={styles.actions}>
              {q.options && keyFor !== q.id && <Button size="sm" disabled={busy} aria-label={`Correct the key of ${name}`} onClick={() => setKeyFor(q.id)}>Correct the key</Button>}
              <Button size="sm" variant="quiet" disabled={busy} aria-label={`Cancel ${name}`} onClick={() => setSure({ kind: 'cancel', question: q })}>Cancel question</Button>
            </div>
          )}
        </div>
        <span className={styles.marks} aria-label={marksText(q.marks)}>{q.marks}</span>
      </li>
    );
  };

  return (
    <>
      {data.status === 'making' && <Notice tone="info">A new test is being written. This takes a few minutes; you can close the page. Below is the old one.</Notice>}
      {data.status === 'failed' && <Notice onRetry={make} retrying={busy}>{data.error || 'The test couldn’t be made.'}</Notice>}
      {data.missing.length > 0 && (data.locked
        ? <Notice tone="info">The units have changed since students started: nothing is asked about {data.missing.join(', ')}. The test stays the same for everyone.</Notice>
        : <Notice tone="warn">Nothing is asked about {data.missing.join(', ')}, so students can’t open the test. Make it again to cover every unit.</Notice>)}
      {data.outdated && !data.locked && <Notice tone="warn">Units of this module were changed after the test was made. It still asks about every unit.</Notice>}
      {data.locked && <Notice tone="info">Students have started this test, so its questions and marks stay as they are. You can still correct a wrong key or cancel a question. Both count for everyone, also for tests that are already marked.</Notice>}

      <article className={styles.paper} aria-label="Question paper">
        <header className={styles.head}>
          <div>
            <h2>{moduleName(data)}</h2>
            <p>{data.questions} {data.questions === 1 ? 'question' : 'questions'}, {marksText(data.marks)}</p>
          </div>
          {ready && <p className={`${styles.stamp} ${data.published ? styles.out : ''}`}>{data.published ? 'Published' : 'Draft'}</p>}
        </header>
        {SECTIONS.map(({ type, title }) => {
          const items = data.items.filter(q => q.type === type);
          return items.length > 0 && (
            <section key={type} aria-label={title}>
              <h3 className={styles.section}>{title}</h3>
              <ol className={styles.questions}>{items.map(row)}</ol>
            </section>
          );
        })}
      </article>

      {canEdit && (
        <div className={styles.foot}>
          <Button variant="quiet" disabled={busy} onClick={() => setSure({ kind: 'again' })}>Make all again</Button>
          {data.published
            ? <Button disabled={busy} onClick={() => publish(false)}>Take back</Button>
            : <Button variant="primary" busy={busy && change.variables?.id === 'all'} disabled={busy || data.missing.length > 0 || !!editing} onClick={() => publish(true)}>Publish the test</Button>}
        </div>
      )}

      <ConfirmDialog isOpen={sure?.kind === 'again'} onClose={() => setSure(null)} onConfirm={make} busy={busy} title="Make the whole test again?" confirmLabel="Make all again">
        <p>Every question is replaced, your edits too. {data.published ? 'Students can’t open the test until you publish the new one.' : 'You can read the new one before you publish it.'}</p>
      </ConfirmDialog>
      <ConfirmDialog isOpen={sure?.kind === 'cancel'} onClose={() => setSure(null)} busy={busy} title="Cancel this question?" confirmLabel="Cancel question"
        onConfirm={() => sure?.question && change.mutate({ id: sure.question.id, run: () => moduleTestApi.cancel(courseCode, moduleNo, sure.question.id), done: 'The question is cancelled' })}>
        <p>It stops counting for every student, and the test is worth {marksText(data.marks - (sure?.question?.marks ?? 0))} from now on. This can’t be undone.</p>
      </ConfirmDialog>
      <ConfirmDialog isOpen={sure?.kind === 'key'} onClose={() => setSure(null)} busy={busy} title="Change the correct option?" confirmLabel="Change the key"
        onConfirm={() => sure?.question && change.mutate({ id: sure.question.id, run: () => moduleTestApi.correctKey(courseCode, moduleNo, sure.question.id, sure.index), done: 'The key is corrected' })}>
        <p>“{sure?.question?.options?.[sure.index]}” becomes the correct answer for every student, and report cards change with it.</p>
      </ConfirmDialog>
    </>
  );
}

function QuestionForm({ type, values, busy, disabled, onChange, onCancel, onSave }: {
  type: TestQuestionType;
  values: TestQuestionEdit;
  busy: boolean;
  disabled: boolean;
  onChange: (values: TestQuestionEdit) => void;
  onCancel: () => void;
  onSave: () => void;
}) {
  const { question, answer, options, correct_index, points } = values;
  const total = points?.reduce((sum, p) => sum + p.marks, 0) ?? 1;
  const complete = question.trim() && (options
    ? options.every(o => o.trim()) && new Set(options.map(o => o.trim())).size === options.length
    : answer.trim() && points?.length && points.every(p => p.text.trim() && p.marks >= 1 && p.marks <= 20));
  return (
    <form className={styles.form} onSubmit={e => { e.preventDefault(); if (complete && !disabled) onSave(); }}>
      <label>Question<textarea rows={3} maxLength={4000} value={question} autoFocus onChange={e => onChange({ ...values, question: e.target.value })} /></label>
      {options && (
        <fieldset>
          <legend>Options. Pick the correct one.</legend>
          {options.map((o, i) => (
            <div key={i} className={styles.line}>
              <input type="radio" name="correct" checked={i === correct_index} aria-label={`Option ${i + 1} is correct`} onChange={() => onChange({ ...values, correct_index: i })} />
              <input value={o} maxLength={1000} aria-label={`Option ${i + 1}`} onChange={e => onChange({ ...values, options: options.with(i, e.target.value) })} />
            </div>
          ))}
        </fieldset>
      )}
      <label>{type === 'mcq' ? 'Why it is correct' : 'Model answer'}<textarea rows={type === 'long_answer' ? 7 : 3} maxLength={4000} value={answer} onChange={e => onChange({ ...values, answer: e.target.value })} /></label>
      {points && (
        <fieldset>
          <legend>Marks are given for</legend>
          {points.map((p, i) => (
            <div key={i} className={styles.line}>
              <input value={p.text} maxLength={500} aria-label={`Marking point ${i + 1}`} onChange={e => onChange({ ...values, points: points.with(i, { ...p, text: e.target.value }) })} />
              <input type="number" min={1} max={20} value={p.marks || ''} aria-label={`Marks for point ${i + 1}`} onChange={e => onChange({ ...values, points: points.with(i, { ...p, marks: Math.floor(Number(e.target.value)) || 0 }) })} />
              <button type="button" className={styles.icon} disabled={points.length === 1} aria-label={`Remove point ${i + 1}`} onClick={() => onChange({ ...values, points: points.toSpliced(i, 1) })}><Trash2 size={17} aria-hidden="true" /></button>
            </div>
          ))}
          <div className={styles.actions}>
            <Button size="sm" variant="quiet" disabled={points.length >= 12} onClick={() => onChange({ ...values, points: [...points, { text: '', marks: 1 }] })}><Plus size={16} aria-hidden="true" />Add a point</Button>
            <span className={styles.where} role="status">Worth {marksText(total)}</span>
          </div>
        </fieldset>
      )}
      <div className={styles.actions}>
        <Button size="sm" disabled={disabled} onClick={onCancel}>Cancel</Button>
        <Button size="sm" type="submit" variant="primary" busy={busy} disabled={disabled || !complete}>Save</Button>
      </div>
    </form>
  );
}
