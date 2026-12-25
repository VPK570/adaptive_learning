"use client";

import React from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { ChevronRight, Lock } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import { CourseIcon } from '@/app/components/CourseIcon';
import { Pen } from '@/app/components/Pen';
import { ButtonLink, Empty, Loading, Notice, PageHead } from '@/app/components/ui';
import type { RevisionModule, RevisionSubject } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { moduleTestHref, revisionHref, revisionQuery, roadmapHref } from '@/lib/queries';
import { usePageTitle } from '@/lib/usePageTitle';
import styles from './Revision.module.css';

/** The contents page of a corrections notebook: every module, and whether there is something to correct in it (#219). */
export default function RevisionPage() {
  usePageTitle('Revision');
  const { data, error, isFetching, refetch } = useQuery(revisionQuery);
  const subjects = data?.filter(s => s.modules.length > 0) ?? [];
  return (
    <AppShell role="student" nav="revision">
      <PageHead title="Revision">
        Everything you got wrong or were slow on, module by module. Practise it again until it’s corrected.
      </PageHead>
      {error && !data ? (
        <Notice onRetry={() => refetch()} retrying={isFetching}>{getErrorMessage(error, 'Couldn’t load your revision.')}</Notice>
      ) : !data ? (
        <Loading label="Loading your revision" lines={7} />
      ) : subjects.length === 0 ? (
        <Empty title="Nothing to revise yet" action={<ButtonLink variant="primary" href="/student/dashboard">Go to your subjects</ButtonLink>}>
          A module opens here once you’ve finished its units on the roadmap and handed in its test. None of your subjects has a roadmap yet.
        </Empty>
      ) : (
        <div className={styles.contents}>{subjects.map(s => <Subject key={s.course_code} subject={s} />)}</div>
      )}
    </AppShell>
  );
}

function Subject({ subject }: { subject: RevisionSubject }) {
  const id = `subject-${subject.course_code}`;
  return (
    <section aria-labelledby={id}>
      <h2 id={id}><CourseIcon icon={subject.icon} /> {subject.course_name}</h2>
      <ul className={styles.index}>
        {subject.modules.map(m => <li key={m.module_no}><Row code={subject.course_code} module={m} /></li>)}
      </ul>
    </section>
  );
}

function Row({ code, module: m }: { code: string; module: RevisionModule }) {
  const number = <span className={styles.no} aria-hidden="true">{m.module_no || ''}</span>;
  const name = <>{m.module_no > 0 && <span className="sr-only">Module {m.module_no}: </span>}{m.title}</>;
  if (m.locked) {
    const next = m.unit_left ? { href: roadmapHref(code, null, m.unit_left), label: 'Go to the unit' }
      : m.test === 'making' ? null : { href: moduleTestHref(code, m.module_no), label: 'Go to the test' };
    return (
      <div className={`${styles.row} ${styles.locked}`}>
        {number}
        <div>
          <h3>{name}</h3>
          <p><Lock size={15} aria-hidden="true" /> <span className="sr-only">Locked. </span>{m.locked}</p>
        </div>
        {next && <ButtonLink size="sm" href={next.href}>{next.label}<span className="sr-only"> for {m.title}</span></ButtonLink>}
      </div>
    );
  }
  const total = m.to_correct + m.corrected;
  return (
    <Link href={revisionHref(code, m.module_no)} className={styles.row}>
      {number}
      <div>
        <h3>{name}</h3>
        <p>
          {total === 0 ? 'No mistakes. Read the short summary before the exam.'
            : m.to_correct === 0 ? `All ${total} corrected`
            : `${m.to_correct} to correct${m.corrected ? `, ${m.corrected} corrected` : ''}`}
        </p>
      </div>
      {m.to_correct === 0
        ? <span className={styles.signed} aria-hidden="true"><Pen mark="tick" />Seen</span>
        : <ChevronRight className={styles.go} size={22} aria-hidden="true" />}
    </Link>
  );
}
