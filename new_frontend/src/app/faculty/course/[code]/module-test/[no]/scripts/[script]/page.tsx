"use client";

import React, { use, useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import AppShell from '@/app/components/AppShell';
import MarkedAnswer, { RESULT } from '@/app/components/MarkedAnswer';
import { useToast } from '@/app/components/ToastContext';
import { Button, ButtonLink, Loading, Notice, PageHead } from '@/app/components/ui';
import { moduleTestApi } from '@/lib/api/moduleTest';
import type { ScriptItem } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { scriptHref, scriptsQuery, testPaperHref } from '@/lib/queries';
import { friendlyDate } from '@/lib/study';
import { usePageTitle } from '@/lib/usePageTitle';
import styles from './Script.module.css';

/** One student's script, to read and to look at the marks again (#217, #218). */
export default function ScriptPage({ params }: { params: Promise<{ code: string; no: string; script: string }> }) {
  const { code: raw, no, script } = use(params);
  const code = decodeURIComponent(raw);
  const moduleNo = Number(no);
  const { data, error, isFetching, refetch } = useQuery({ queryKey: ['script', code, moduleNo, script], queryFn: () => moduleTestApi.script(code, moduleNo, script), refetchOnWindowFocus: false });
  const list = useQuery(scriptsQuery(code, moduleNo)).data?.scripts.filter(s => s.submitted_at) ?? [];
  const at = list.findIndex(s => s.script === script);
  usePageTitle(data ? `${data.name}’s script` : 'Script');

  // The browser looked for #question-7 before there were any questions.
  const loaded = !!data;
  useEffect(() => {
    if (loaded && window.location.hash) document.getElementById(window.location.hash.slice(1))?.scrollIntoView();
  }, [loaded]);

  return (
    <AppShell role="faculty" nav="home" back={{ href: `${testPaperHref(code, moduleNo)}?tab=scripts`, label: 'Back to the scripts' }}>
      {error && !data ? <Notice onRetry={() => refetch()} retrying={isFetching}>{getErrorMessage(error, 'Couldn’t load the script.')}</Notice>
        : !data ? <Loading label="Loading the script" lines={10} /> : (
          <div className={styles.script}>
            <PageHead title={data.name}>
              {data.marks} out of {data.total}{data.unmarked > 0 && ` so far, ${data.unmarked} not marked yet`}. Handed in {friendlyDate(data.submitted_at).replace(/^(Today|Yesterday)$/, d => d.toLowerCase())}{data.name !== data.email && ` by ${data.email}`}.
            </PageHead>
            <nav aria-label="Questions">
              <ol className={styles.index}>
                {data.items.map(i => (
                  <li key={i.id}>
                    <a href={`#question-${i.number}`} className={i.recheck?.status === 'open' ? styles.asked : undefined}>
                      <span className="sr-only">Question </span>{i.number}
                      <span className="sr-only">, {RESULT[i.result].toLowerCase()}</span>
                      {i.recheck?.status === 'open' && <span> recheck</span>}
                    </a>
                  </li>
                ))}
              </ol>
            </nav>
            <div>
              {data.items.map(i => (
                <MarkedAnswer key={i.id} item={i} own={false} link={<p className={styles.where}>{i.topic}. {i.source.document}, page {i.source.page}</p>}>
                  {i.points && i.result !== 'cancelled' && (
                    <Decision key={`${i.marks}-${i.changes.length}`} code={code} moduleNo={moduleNo} script={script} item={i} />
                  )}
                </MarkedAnswer>
              ))}
            </div>
            <nav className={styles.turn} aria-label="Scripts">
              {at > 0 ? <ButtonLink href={scriptHref(code, moduleNo, list[at - 1].script)}>Previous script</ButtonLink> : <span />}
              {at >= 0 && at < list.length - 1 && <ButtonLink href={scriptHref(code, moduleNo, list[at + 1].script)}>Next script</ButtonLink>}
            </nav>
          </div>
        )}
    </AppShell>
  );
}

/** Keep the marks or change them, per marking point. */
function Decision({ code, moduleNo, script, item }: { code: string; moduleNo: number; script: string; item: ScriptItem }) {
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const asked = item.recheck?.status === 'open';
  const [open, setOpen] = useState(asked);
  const [given, setGiven] = useState(() => item.points.map(p => p.given ?? 0));
  const [note, setNote] = useState('');
  const total = given.reduce((a, b) => a + b, 0);
  const changed = item.marks === null || given.some((g, i) => g !== item.points[i].given);
  const decide = useMutation({
    mutationFn: () => moduleTestApi.setMarks(code, moduleNo, script, item.id, { points: given, note, seen: item.marks }),
    onSuccess: data => {
      queryClient.setQueryData(['script', code, moduleNo, script], data);
      void queryClient.invalidateQueries({ queryKey: scriptsQuery(code, moduleNo).queryKey });
      void queryClient.invalidateQueries({ queryKey: ['units', code] });
      showToast(changed ? 'The new marks are on the report card' : 'The marks stay as they are', 'success');
    },
    onError: err => showToast(getErrorMessage(err, 'Couldn’t save the marks'), 'error'),
  });
  if (!open) return <p><Button size="sm" onClick={() => setOpen(true)}>{item.marks === null ? 'Mark it yourself' : 'Change the marks'}<span className="sr-only"> of question {item.number}</span></Button></p>;
  return (
    <form className={styles.decision} aria-label={`Marks for question ${item.number}`} onSubmit={e => { e.preventDefault(); if (!decide.isPending) decide.mutate(); }}>
      {asked && <div className={styles.reason}><p><strong>Asked for a recheck</strong></p><p>{item.recheck.reason ? `“${item.recheck.reason}”` : 'No reason given.'}</p></div>}
      <fieldset disabled={decide.isPending}>
        <legend>Marks per point</legend>
        {item.points.map((p, i) => (
          <label key={i}>
            <span>Point {i + 1}</span>
            <select aria-label={`Point ${i + 1}: ${p.text}`} value={given[i]} onChange={e => setGiven(given.with(i, Number(e.target.value)))}>
              {Array.from({ length: p.marks + 1 }, (_, n) => <option key={n} value={n}>{n} of {p.marks}</option>)}
            </select>
          </label>
        ))}
        <p role="status">Together {total} out of {item.of}</p>
        <label className={styles.note}>A note to the student, if you like<textarea rows={2} maxLength={1000} value={note} onChange={e => setNote(e.target.value)} /></label>
      </fieldset>
      <div className={styles.actions}>
        <Button size="sm" type="submit" variant="primary" busy={decide.isPending} disabled={decide.isPending || (!changed && !asked)}>
          {changed ? `Give ${total} ${total === 1 ? 'mark' : 'marks'}` : `Keep ${item.marks} ${item.marks === 1 ? 'mark' : 'marks'}`}
        </Button>
        {!asked && <Button size="sm" variant="quiet" disabled={decide.isPending} onClick={() => setOpen(false)}>Cancel</Button>}
      </div>
    </form>
  );
}
