"use client";

import React, { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { StudyText } from '@/app/components/Markdown';
import { useToast } from '@/app/components/ToastContext';
import { Button, Loading, Notice, Tag } from '@/app/components/ui';
import { roadmapApi } from '@/lib/api/roadmap';
import type { ContentState, UnitCard, UnitItemEdit, UnitQuestion } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import styles from './RoadmapPanel.module.css';

export function ContentTag({ state }: { state: ContentState }) {
  if (state.status === 'making') return <Tag>Making cards and quiz…</Tag>;
  if (state.status === 'failed') return <Tag tone="bad">Cards and quiz failed</Tag>;
  if (state.status === 'none') return <Tag tone="warn">No cards or quiz</Tag>;
  return state.outdated ? <Tag tone="warn">Cards and quiz are from before the last change</Tag> : null;
}

export const editOf = (item: UnitCard | UnitQuestion): UnitItemEdit => ('options' in item
  ? { question: item.question, options: item.options, correct_index: item.correct_index, explanation: item.explanation }
  : { question: item.question, answer: item.answer });

/** The cards and questions every student gets in a unit (#202). */
export default function UnitContent({ courseCode, unitId }: { courseCode: string; unitId: string }) {
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const queryKey = ['unit-content', courseCode, unitId];
  const { data, error, isFetching, refetch } = useQuery({
    queryKey,
    queryFn: () => roadmapApi.content(courseCode, unitId),
    refetchOnWindowFocus: false,
    refetchInterval: q => (q.state.data?.status === 'making' ? 5000 : false),
  });
  const [editing, setEditing] = useState<{ id: string; values: UnitItemEdit } | null>(null);
  const [confirming, setConfirming] = useState(false);

  const change = useMutation({
    mutationFn: ({ run }: { id: string; run: () => ReturnType<typeof roadmapApi.content>; done: string }) => run(),
    onSuccess: (content, { done }) => {
      queryClient.setQueryData(queryKey, content);
      setEditing(null);
      setConfirming(false);
      showToast(done, 'success');
      void queryClient.invalidateQueries({ queryKey: ['units', courseCode] });
      void queryClient.invalidateQueries({ queryKey: ['reports', courseCode] });
    },
    onError: err => showToast(getErrorMessage(err, 'Couldn’t save the change'), 'error'),
  });
  const busy = change.isPending;

  if (error && !data) return <Notice onRetry={() => refetch()} retrying={isFetching}>{getErrorMessage(error, 'Couldn’t load the cards and quiz.')}</Notice>;
  if (!data) return <Loading label="Loading the cards and quiz" lines={8} />;

  const makeAll = () => change.mutate({ id: 'all', run: () => roadmapApi.makeContent(courseCode, unitId), done: 'Making the cards and quiz' });
  const empty = !data.cards.length && !data.questions.length;

  const row = (item: UnitCard | UnitQuestion, label: string) => {
    const name = `${label}: ${item.question}`;
    const mine = busy && change.variables?.id === item.id;
    if (editing?.id === item.id) {
      return (
        <li key={item.id}>
          <ItemForm values={editing.values} busy={mine} disabled={busy} onChange={values => setEditing({ id: item.id, values })} onCancel={() => setEditing(null)}
            onSave={() => change.mutate({ id: item.id, run: () => roadmapApi.editItem(courseCode, unitId, item.id, editing.values), done: 'Saved' })} />
        </li>
      );
    }
    return (
      <li key={item.id}>
        <p className={styles.itemQuestion}><StudyText text={item.question} /></p>
        {'options' in item ? (
          <>
            <ul className={styles.itemOptions}>
              {item.options.map((o, i) => <li key={i} className={i === item.correct_index ? styles.itemRight : undefined}><StudyText text={o} />{i === item.correct_index && <span className="sr-only"> (correct)</span>}</li>)}
            </ul>
            {item.explanation && <p className={styles.hint}><StudyText text={item.explanation} /></p>}
          </>
        ) : <p><StudyText text={item.answer} /></p>}
        <p className={styles.hint}>{label}. {item.source.document}, page {item.source.page}{item.source.quote && <>: “{item.source.quote}”</>}{item.edited && ' (edited)'}</p>
        <div className={styles.row}>
          <Button size="sm" disabled={busy} aria-label={`Edit ${name}`} onClick={() => setEditing({ id: item.id, values: editOf(item) })}>Edit</Button>
          <Button size="sm" variant="quiet" busy={mine} disabled={busy} aria-label={`Replace ${name}`}
            onClick={() => change.mutate({ id: item.id, run: () => roadmapApi.remakeItem(courseCode, unitId, item.id), done: 'Replaced with a new one' })}>Replace</Button>
          <Button size="sm" variant="quiet" disabled={busy} aria-label={`Delete ${name}`}
            onClick={() => change.mutate({ id: item.id, run: () => roadmapApi.deleteItem(courseCode, unitId, item.id), done: 'Deleted' })}>Delete</Button>
        </div>
      </li>
    );
  };

  return (
    <div className={styles.content}>
      {data.status === 'making' && <Notice tone="info">The cards and quiz are being made. This takes a few minutes; you can close this.{!empty && ' Students get the ones below until then.'}</Notice>}
      {data.status === 'failed' && <Notice onRetry={makeAll} retrying={busy}>{data.error || 'The cards and quiz couldn’t be made.'}</Notice>}
      {data.status === 'none' && <Notice tone="warn" onRetry={makeAll} retrying={busy} retryLabel="Make them">This unit has no cards or quiz yet.</Notice>}
      {data.outdated && <Notice tone="warn">The topics or pages of this unit were changed after these were made.</Notice>}
      {data.status === 'ready' && (confirming ? (
        <Notice tone="warn">
          <p>All cards and questions are replaced, your edits too. Students who have begun a round or quiz finish it with the old ones.</p>
          <div className={styles.row}>
            <Button size="sm" disabled={busy} onClick={() => setConfirming(false)}>Cancel</Button>
            <Button size="sm" variant="primary" busy={busy} disabled={busy} onClick={makeAll}>Make all again</Button>
          </div>
        </Notice>
      ) : <div><Button size="sm" disabled={busy} onClick={() => setConfirming(true)}>Make all again</Button></div>)}
      {!empty && (
        <>
          <p className={styles.hint}>Changes to a card or question reach every student who hasn’t answered it, also in rounds and quizzes they’ve begun.</p>
          <section aria-labelledby="content-cards">
            <h3 id="content-cards">Flashcards</h3>
            <ul className={styles.items}>{data.cards.map(c => row(c, `Round ${c.round}`))}</ul>
          </section>
          <section aria-labelledby="content-quiz">
            <h3 id="content-quiz">Quiz</h3>
            <ul className={styles.items}>{data.questions.map(q => row(q, { easy: 'Easy', medium: 'Medium', hard: 'Hard' }[q.difficulty]))}</ul>
          </section>
        </>
      )}
    </div>
  );
}

export function ItemForm({ values, busy, disabled, onChange, onCancel, onSave }: {
  values: UnitItemEdit;
  busy: boolean;
  disabled: boolean;
  onChange: (values: UnitItemEdit) => void;
  onCancel: () => void;
  onSave: () => void;
}) {
  const { question, answer, options, correct_index, explanation } = values;
  const complete = question.trim() && (options ? options.every(o => o.trim()) && new Set(options.map(o => o.trim())).size === options.length : answer?.trim());
  return (
    <form className={styles.itemForm} onSubmit={e => { e.preventDefault(); if (complete && !disabled) onSave(); }}>
      <label>Question<textarea rows={2} maxLength={2000} value={question} autoFocus onChange={e => onChange({ ...values, question: e.target.value })} /></label>
      {options ? (
        <>
          <fieldset>
            <legend>Options. Pick the correct one.</legend>
            {options.map((o, i) => (
              <div key={i} className={styles.itemOption}>
                <input type="radio" name="correct" checked={i === correct_index} aria-label={`Option ${i + 1} is correct`} onChange={() => onChange({ ...values, correct_index: i })} />
                <input value={o} maxLength={1000} aria-label={`Option ${i + 1}`} onChange={e => onChange({ ...values, options: options.with(i, e.target.value) })} />
              </div>
            ))}
          </fieldset>
          <label>Explanation<textarea rows={2} maxLength={4000} value={explanation} onChange={e => onChange({ ...values, explanation: e.target.value })} /></label>
        </>
      ) : <label>Answer<textarea rows={2} maxLength={4000} value={answer} onChange={e => onChange({ ...values, answer: e.target.value })} /></label>}
      <div className={styles.row}>
        <Button size="sm" disabled={disabled} onClick={onCancel}>Cancel</Button>
        <Button size="sm" type="submit" variant="primary" busy={busy} disabled={disabled || !complete}>Save</Button>
      </div>
    </form>
  );
}
