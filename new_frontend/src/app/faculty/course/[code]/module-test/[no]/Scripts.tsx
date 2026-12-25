"use client";

import React from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { Empty, Loading, Notice } from '@/app/components/ui';
import { getErrorMessage } from '@/lib/errors';
import { scriptHref, scriptsQuery } from '@/lib/queries';
import { friendlyDate } from '@/lib/study';
import styles from './Scripts.module.css';

const day = (iso: string) => friendlyDate(iso).replace(/^(Today|Yesterday)$/, d => d.toLowerCase());

/** The pile of answer books on the desk, the ones with a request on top (#217, #218). */
export default function Scripts({ courseCode, moduleNo }: { courseCode: string; moduleNo: number }) {
  const { data, error, isFetching, refetch } = useQuery(scriptsQuery(courseCode, moduleNo));
  if (error && !data) return <Notice onRetry={() => refetch()} retrying={isFetching}>{getErrorMessage(error, 'Couldn’t load the scripts.')}</Notice>;
  if (!data) return <Loading label="Loading the scripts" lines={6} />;
  if (!data.scripts.length) return <Empty title="No scripts yet">A script appears here as soon as a student starts the test.</Empty>;
  const handedIn = data.scripts.filter(s => s.submitted_at);
  const writing = data.scripts.filter(s => !s.submitted_at);

  return (
    <div className={styles.desk}>
      {data.rechecks.length > 0 && (
        <section aria-labelledby="rechecks-title">
          <h2 id="rechecks-title">Asked for a recheck</h2>
          <ul className={styles.asked}>
            {data.rechecks.map(r => (
              <li key={`${r.script}-${r.number}`}>
                <Link href={scriptHref(courseCode, moduleNo, r.script, r.number)}>Question {r.number}, {r.name}</Link>
                <p>{r.reason ? `“${r.reason}”` : 'No reason given.'}</p>
              </li>
            ))}
          </ul>
        </section>
      )}
      <section aria-labelledby="scripts-title">
        <h2 id="scripts-title">Handed in</h2>
        {handedIn.length ? (
          <ol className={styles.pile}>
            {handedIn.map(s => (
              <li key={s.script}>
                <Link href={scriptHref(courseCode, moduleNo, s.script)} className={styles.book}>
                  <span className={styles.name}>
                    <strong>{s.name}</strong>
                    <span>{s.name !== s.email && `${s.email}, `}handed in {day(s.submitted_at)}</span>
                  </span>
                  <span className={styles.marks}>
                    <strong>{s.marks}</strong> out of {s.total}
                    {s.unmarked > 0 && <span className={styles.open}>{s.unmarked} not marked yet</span>}
                  </span>
                  {s.rechecks > 0 && <span className={styles.flag}>{s.rechecks} to recheck</span>}
                </Link>
              </li>
            ))}
          </ol>
        ) : <p>Nobody has handed in yet.</p>}
      </section>
      {writing.length > 0 && (
        <section aria-labelledby="writing-title">
          <h2 id="writing-title">Still writing</h2>
          <ul className={styles.writing}>{writing.map(s => <li key={s.script}>{s.name}, since {day(s.started_at)}</li>)}</ul>
        </section>
      )}
      <p className={styles.hint}>Names are shown here only, so that you can answer for the marks. Analytics stay anonymous.</p>
    </div>
  );
}
