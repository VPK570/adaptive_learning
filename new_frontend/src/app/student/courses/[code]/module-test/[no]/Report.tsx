"use client";

import React, { useEffect, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useSearchParams } from 'next/navigation';
import MarkedAnswer, { RESULT } from '@/app/components/MarkedAnswer';
import { Pen } from '@/app/components/Pen';
import SourceLink, { isReturning } from '@/app/components/SourceLink';
import StepRewardView from '@/app/components/StepReward';
import { useToast } from '@/app/components/ToastContext';
import { Button, Loading, Mark, Notice } from '@/app/components/ui';
import { moduleTestApi } from '@/lib/api/moduleTest';
import type { ScriptItem, ScriptReport, StepReward, TestReport } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { moduleName, roadmapQuery } from '@/lib/queries';
import { duration, friendlyDate } from '@/lib/study';
import Waiting from './Waiting';
import styles from './Report.module.css';

/** What comes back after handing in: the wait, and then the report card (#216). */
export default function Report({ courseCode, moduleNo, reward }: { courseCode: string; moduleNo: number; reward: StepReward | null }) {
  const queryClient = useQueryClient();
  const { data, error, isFetching, refetch } = useQuery({
    queryKey: ['test-report', courseCode, moduleNo],
    queryFn: () => moduleTestApi.report(courseCode, moduleNo),
    refetchInterval: q => (q.state.data?.state === 'marking' ? 5000 : false),
  });
  const ready = data?.state === 'ready';
  useEffect(() => {
    if (ready) void queryClient.invalidateQueries({ queryKey: roadmapQuery(courseCode).queryKey });
  }, [ready, queryClient, courseCode]);

  if (error && !data) return <Notice onRetry={() => refetch()} retrying={isFetching}>{getErrorMessage(error, 'Couldn’t load your report card.')}</Notice>;
  if (!data) return <Loading label="Loading your report card" lines={10} />;
  if (data.state === 'marking') return <Waiting marked={data.marked} written={data.written} reward={reward} />;
  return <Card courseCode={courseCode} moduleNo={moduleNo} report={data} reward={reward} />;
}

/** What a teacher would write at the top. Honest about the marks, and always about what to do next. */
function remark({ marks, total, unmarked_marks, topics }: ScriptReport): [string, string] {
  const of = total - unmarked_marks;
  const share = of ? marks / of : 0;
  const weak = topics.filter(t => t.level === 'weak').at(-1);
  const strong = topics.find(t => t.level === 'strong');
  const next = weak ? `Look at ${weak.topic} again next.` : 'Look at the crosses below once more.';
  if (share === 1) return ['Full marks!', 'Not a single cross. You know this module.'];
  if (share >= 0.85) return ['Excellent work.', `You know this module. ${next}`];
  if (share >= 0.65) return ['Good work.', next];
  if (share >= 0.4) return ['You’re getting there.', `${strong ? `${strong.topic} went well. ` : ''}${next}`];
  return ['This was a hard one.', `It shows where to go from here${strong ? `, and ${strong.topic} already went well` : ''}. ${weak ? `Begin with ${weak.topic}: read the page a question links to, then compare your answer with the model answer.` : 'Take the questions below one at a time.'}`];
}

const seenKey = (scriptId: string) => `report-seen:${scriptId}`;

/** The one time a student can ask for a second look at a written answer, and what became of it (#218). */
function Recheck({ courseCode, moduleNo, item }: { courseCode: string; moduleNo: number; item: ScriptItem }) {
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState('');
  const send = useMutation({
    mutationFn: () => moduleTestApi.recheck(courseCode, moduleNo, item.id, reason),
    onSuccess: report => {
      queryClient.setQueryData(['test-report', courseCode, moduleNo], report);
      showToast('Your request is with your faculty', 'success');
    },
    onError: err => showToast(getErrorMessage(err, 'Couldn’t send the request'), 'error'),
  });
  if (item.result === 'cancelled') return null;
  if (item.recheck) {
    return (
      <div className={styles.slip}>
        <p><strong>{item.recheck.status === 'open' ? 'Recheck requested' : 'Recheck answered'}</strong></p>
        {item.recheck.reason && <p>You wrote: “{item.recheck.reason}”</p>}
        {item.recheck.status === 'open' && <p>Your faculty will look at it. The answer appears here.</p>}
      </div>
    );
  }
  if (!item.can_recheck) return null;
  if (!open) return <p><Button size="sm" onClick={() => setOpen(true)}>Ask for a recheck<span className="sr-only"> of question {item.number}</span></Button></p>;
  return (
    <form className={styles.slip} onSubmit={e => { e.preventDefault(); if (!send.isPending) send.mutate(); }}>
      <label>
        What should your faculty look at? You can leave this empty.
        <textarea rows={3} maxLength={500} autoFocus value={reason} onChange={e => setReason(e.target.value)} />
      </label>
      <p>You can ask once for this question.</p>
      <div>
        <Button size="sm" type="submit" variant="primary" busy={send.isPending} disabled={send.isPending}>Send request</Button>
        <Button size="sm" variant="quiet" disabled={send.isPending} onClick={() => setOpen(false)}>Cancel</Button>
      </div>
    </form>
  );
}

function Card({ courseCode, moduleNo, report, reward }: { courseCode: string; moduleNo: number; report: Extract<TestReport, { state: 'ready' }>; reward: StepReward | null }) {
  const returning = isReturning(useSearchParams());
  // The teacher's pen goes round the total once, when the marks are new.
  const [fresh] = useState(() => {
    try { return !returning && !localStorage.getItem(seenKey(report.script_id)); } catch { return false; }
  });
  useEffect(() => {
    try { localStorage.setItem(seenKey(report.script_id), '1'); } catch { /* it is drawn again next time */ }
  }, [report.script_id]);
  const { items, counts, topics } = report;
  const [title, text] = remark(report);
  const slow = items.filter(i => i.pace === 'slow' && !i.blank && i.result !== 'cancelled');
  const quick = items.filter(i => i.pace === 'quick' && !i.blank && i.result !== 'cancelled');
  const jump = (item: ScriptItem) => <a key={item.id} href={`#question-${item.number}`}>question {item.number}</a>;

  return (
    <div className={`${styles.card} ${fresh ? styles.fresh : ''}`}>
      <header className={styles.head}>
        <div>
          <h1>Report card</h1>
          <p className={styles.sub}>{moduleName(report)}, handed in {friendlyDate(report.submitted_at).replace(/^(Today|Yesterday)$/, d => d.toLowerCase())}</p>
          <p className={styles.remark}><strong>{title}</strong> {text}</p>
        </div>
        <p className={styles.total}>
          <Pen mark="ring" className={styles.ring} />
          <strong>{report.marks}</strong>
          <span>out of {report.total}{report.unmarked > 0 && ', so far'}</span>
        </p>
      </header>

      {report.unmarked > 0 && (
        <Notice tone="info">{report.unmarked === 1 ? 'One answer' : `${report.unmarked} answers`}, worth {report.unmarked_marks} {report.unmarked_marks === 1 ? 'mark' : 'marks'}, couldn’t be marked yet. {report.unmarked === 1 ? 'It isn’t' : 'They aren’t'} counted as zero: we keep trying, and your total goes up when {report.unmarked === 1 ? 'it earns' : 'they earn'} marks.</Notice>
      )}
      {reward && <StepRewardView reward={reward} />}

      <section aria-labelledby="marks-title">
        <h2 id="marks-title">Marks</h2>
        {/* The table on the front of an exam script. */}
        <ol className={styles.table}>
          {items.map(i => (
            <li key={i.id} className={styles[i.result]}>
              <a href={`#question-${i.number}`} aria-label={`Question ${i.number}: ${i.marks === null ? RESULT[i.result].toLowerCase() : `${i.marks} out of ${i.of}, ${RESULT[i.result].toLowerCase()}`}`}>
                <span>{i.number}</span>
                <strong>{i.marks ?? (i.result === 'cancelled' ? '–' : '?')}</strong>
              </a>
            </li>
          ))}
          <li className={styles.sum}><div><span>Total</span><strong>{report.marks}</strong></div></li>
        </ol>
        <ul className={styles.counts}>
          <li><Pen mark="tick" />{counts.right} right</li>
          <li><Pen mark="tick" className={styles.partlyPen} />{counts.partly} partly right</li>
          <li><Pen mark="cross" />{counts.wrong} wrong</li>
        </ul>
      </section>

      {topics.length > 0 && (
        <section aria-labelledby="topics-title">
          <h2 id="topics-title">Topics</h2>
          <dl className={styles.topics}>
            {([['strong', 'You know these'], ['fair', 'Nearly there'], ['weak', 'Look at these again']] as const).map(([level, name]) => {
              const some = topics.filter(t => t.level === level);
              return some.length > 0 && (
                <div key={level}>
                  <dt>{name}</dt>
                  {some.map(t => <dd key={t.topic}><Mark value={t.marks / t.of}>{t.topic}</Mark> <span>{t.marks} of {t.of}</span></dd>)}
                </div>
              );
            })}
          </dl>
        </section>
      )}

      {(slow.length > 0 || quick.length > 0) && (
        <section aria-labelledby="time-title">
          <h2 id="time-title">Time</h2>
          <p>Compared with your own usual time for questions like these.</p>
          <ul className={styles.time}>
            {slow.map(i => <li key={i.id}>You took your time on {jump(i)}: {duration(Math.round(i.ms / 1000))}.{i.result === 'right' ? ' It paid off.' : ''}</li>)}
            {quick.map(i => <li key={i.id}>You were quick on {jump(i)}: {duration(Math.round(i.ms / 1000))}.{i.result === 'right' ? ' And right.' : ' Give it a second look.'}</li>)}
          </ul>
        </section>
      )}

      <section aria-labelledby="answers-title">
        <h2 id="answers-title">Your answers</h2>
        <p>Underlined words earned marks; the number says for which point. Written answers are marked automatically against fixed points. If you think one is marked wrongly, ask your faculty to look at it again.</p>
        <div className={styles.answers}>
          {items.map(i => (
            <MarkedAnswer key={i.id} item={i} own link={<SourceLink course={courseCode} source={i.source} id={i.id} about={i.question} />}>
              <Recheck courseCode={courseCode} moduleNo={moduleNo} item={i} />
            </MarkedAnswer>
          ))}
        </div>
      </section>
    </div>
  );
}
