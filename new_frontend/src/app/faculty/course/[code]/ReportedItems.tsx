"use client";

import React, { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import ConfirmDialog from '@/app/components/ConfirmDialog';
import { StudyText } from '@/app/components/Markdown';
import Tally from '@/app/components/Tally';
import { useToast } from '@/app/components/ToastContext';
import { Button, Loading, Notice } from '@/app/components/ui';
import { roadmapApi } from '@/lib/api/roadmap';
import type { ReportedItem, UnitItemEdit } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { REPORT_REASONS } from '@/lib/units';
import { editOf, ItemForm } from './UnitContent';
import styles from './ReportedItems.module.css';

export const reportsQuery = (courseCode: string) => ({
  queryKey: ['reports', courseCode], queryFn: () => roadmapApi.reports(courseCode), staleTime: 30_000,
});

/**
 * Cards and questions that students reported (#209), as a marked paper: the item on the left of the margin line,
 * and in the margin a tally for each thing that is wrong with it, with what students wrote. Never who they are.
 */
export default function ReportedItems({ courseCode }: { courseCode: string }) {
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const query = reportsQuery(courseCode);
  const { data, error, isFetching, refetch } = useQuery({ ...query, refetchOnWindowFocus: false });
  const [editing, setEditing] = useState<{ id: string; values: UnitItemEdit } | null>(null);
  const [removing, setRemoving] = useState<ReportedItem | null>(null);

  const change = useMutation({
    mutationFn: ({ run }: { id: string; run: () => Promise<unknown>; done: string }) => run().then(() => roadmapApi.reports(courseCode)),
    onSuccess: (reports, { done }) => {
      queryClient.setQueryData(query.queryKey, reports);
      setEditing(null);
      setRemoving(null);
      showToast(done, 'success');
      void queryClient.invalidateQueries({ queryKey: ['unit-content', courseCode] });
    },
    onError: err => showToast(getErrorMessage(err, 'Couldn’t save the change'), 'error'),
  });
  const busy = change.isPending;

  return (
    <section aria-labelledby="reports-title">
      <h2 id="reports-title" className={styles.title}>Reported by students</h2>
      {error && !data ? (
        <Notice onRetry={() => refetch()} retrying={isFetching}>{getErrorMessage(error, 'Couldn’t load the reports.')}</Notice>
      ) : !data ? (
        <Loading label="Loading the reports" lines={3} />
      ) : (
        <>
          <p className={styles.hint}>{data.length
            ? 'Reports aren’t signed: you see what is wrong, not who said so. What you change or remove reaches every student who hasn’t answered it yet.'
            : 'Nothing reported. When a student finds something wrong with a card or question, it shows up here.'}</p>
          <ul className={styles.papers}>
            {data.map(reported => {
              const { item, unit } = reported;
              const kind = 'options' in item ? 'question' : 'card';
              const mine = busy && change.variables?.id === item.id;
              return (
                <li key={item.id}>
                  <div className={styles.item}>
                    <p className={styles.where}>{kind === 'card' ? 'Flashcard' : 'Quiz question'} in {unit.title}</p>
                    {editing?.id === item.id ? (
                      <ItemForm values={editing.values} busy={mine} disabled={busy} onChange={values => setEditing({ id: item.id, values })} onCancel={() => setEditing(null)}
                        onSave={() => change.mutate({ id: item.id, run: () => roadmapApi.editItem(courseCode, unit.id, item.id, editing.values), done: `Saved. Students get the corrected ${kind}.` })} />
                    ) : (
                      <>
                        <p className={styles.question}><StudyText text={item.question} /></p>
                        {'options' in item ? (
                          <ol className={styles.options}>
                            {item.options.map((o, i) => <li key={i} className={i === item.correct_index ? styles.right : undefined}><StudyText text={o} />{i === item.correct_index && <span className={styles.key}> (marked correct)</span>}</li>)}
                          </ol>
                        ) : <p><StudyText text={item.answer} /></p>}
                        <p className={styles.hint}>{item.source.document}, page {item.source.page}{item.source.quote && <>: “{item.source.quote}”</>}</p>
                        {reported.wordings.length > 0 && (
                          <div className={styles.hint}>
                            <p>Some students read it in other words:</p>
                            <ul className={styles.wordings}>{reported.wordings.map(w => <li key={w}><StudyText text={w} /></li>)}</ul>
                          </div>
                        )}
                        <div className={styles.actions}>
                          <Button size="sm" disabled={busy} aria-label={`Edit: ${item.question}`} onClick={() => setEditing({ id: item.id, values: editOf(item) })}>Edit</Button>
                          <Button size="sm" disabled={busy} aria-label={`Remove: ${item.question}`} onClick={() => setRemoving(reported)}>Remove</Button>
                          <Button size="sm" variant="quiet" busy={mine && !removing} disabled={busy} aria-label={`Dismiss reports: ${item.question}`}
                            onClick={() => change.mutate({ id: item.id, run: () => roadmapApi.dismissReports(courseCode, item.id), done: `Reports dismissed. The ${kind} stays as it is.` })}>Dismiss reports</Button>
                        </div>
                      </>
                    )}
                  </div>
                  <div className={styles.margin}>
                    <h3 className="sr-only">{reported.reports} {reported.reports === 1 ? 'report' : 'reports'}</h3>
                    <ul>
                      {reported.reasons.map(({ reason, count }) => (
                        <li key={reason}>
                          <span className={styles.count}><Tally count={count} /><span>{count}</span></span>
                          <span>{REPORT_REASONS.find(r => r.value === reason)?.label}</span>
                        </li>
                      ))}
                    </ul>
                    {reported.notes.length > 0 && (
                      <ul className={styles.notes} aria-label="What students wrote">
                        {reported.notes.map((note, i) => <li key={i}>{note}</li>)}
                      </ul>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        </>
      )}
      <ConfirmDialog
        isOpen={!!removing}
        onClose={() => setRemoving(null)}
        title={removing && 'options' in removing.item ? 'Remove this question?' : 'Remove this card?'}
        confirmLabel="Remove"
        busy={busy}
        onConfirm={() => change.mutate({ id: removing!.item.id, run: () => roadmapApi.deleteItem(courseCode, removing!.unit.id, removing!.item.id), done: 'Removed' })}
      >
        <p>It disappears for every student who hasn’t answered it, also in rounds and quizzes they’ve begun. Those who have answered it keep their result.</p>
      </ConfirmDialog>
    </section>
  );
}
