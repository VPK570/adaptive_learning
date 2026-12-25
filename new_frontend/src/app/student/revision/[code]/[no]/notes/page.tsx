"use client";

import React, { use } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import AppShell from '@/app/components/AppShell';
import { StudyText } from '@/app/components/Markdown';
import SourceLink from '@/app/components/SourceLink';
import { useToast } from '@/app/components/ToastContext';
import { Button, Empty, Loading, Notice, PageHead } from '@/app/components/ui';
import { revisionApi } from '@/lib/api/revision';
import type { RevisionNotes } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { moduleName, moduleRevisionQuery, revisionHref } from '@/lib/queries';
import { friendlyDate, plural } from '@/lib/study';
import { usePageTitle } from '@/lib/usePageTitle';
import { useStudyTime } from '@/lib/useStudyTime';
import styles from './Notes.module.css';

/** Short notes for a module (#220), as a page lent by a friend. They are only written when the student asks. */
export default function NotesPage({ params }: { params: Promise<{ code: string; no: string }> }) {
  const { code: raw, no: rawNo } = use(params);
  const code = decodeURIComponent(raw);
  const no = Number(rawNo);
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const queryKey = ['revision-notes', code, no];
  const { data, error, isFetching, refetch } = useQuery({
    queryKey, queryFn: () => revisionApi.notes(code, no), staleTime: 0,
    refetchInterval: q => (q.state.data?.status === 'making' ? 4000 : false),
  });
  const { data: module } = useQuery(moduleRevisionQuery(code, no));
  usePageTitle(module ? `Notes: ${module.title}` : 'Revision notes');
  useStudyTime(data?.notes ? code : null, 'reading');
  const write = useMutation({
    mutationFn: () => revisionApi.writeNotes(code, no),
    onSuccess: notes => queryClient.setQueryData(queryKey, notes),
    onError: err => showToast(getErrorMessage(err, 'Couldn’t start your notes'), 'error'),
  });
  const button = (label: string) => (
    <Button variant="primary" busy={write.isPending} disabled={write.isPending} onClick={() => write.mutate()}>{label}</Button>
  );
  const clean = module?.items.length === 0;

  return (
    <AppShell role="student" nav="revision" back={{ href: revisionHref(code, no), label: 'Back to the list' }}>
      <PageHead title="Revision notes">{module && moduleName(module)}</PageHead>
      {!data ? (
        error ? <Notice onRetry={() => refetch()} retrying={isFetching}>{getErrorMessage(error, 'Couldn’t load your notes.')}</Notice>
          : <Loading label="Loading your notes" lines={8} />
      ) : (
        <>
          {data.status === 'none' && (
            <Empty title={clean ? 'A short summary of this module' : 'Notes on just what went wrong'} action={button('Write my notes')}>
              {clean ? 'You made no mistakes here, so this sums up each unit in a few lines.' : 'They explain the topics you had trouble with, from your course notes only, and every paragraph links to its page.'} It takes a minute or two.
            </Empty>
          )}
          {data.status === 'making' && <Making update={!!data.notes} />}
          {data.status === 'failed' && (
            <Notice onRetry={() => write.mutate()} retrying={write.isPending}>
              {data.error ?? 'Your notes couldn’t be written.'}{data.notes && ' The ones you had are still here.'}
            </Notice>
          )}
          {data.status === 'ready' && data.new_mistakes > 0 && (
            <div className={styles.update}>
              <p><strong>{plural(data.new_mistakes, 'new mistake')}</strong> since these notes were written.</p>
              {button('Update my notes')}
            </div>
          )}
          {data.notes && <Page course={code} notes={data.notes} madeAt={data.made_at} />}
        </>
      )}
    </AppShell>
  );
}

function Making({ update }: { update: boolean }) {
  return (
    <div className={styles.making}>
      <svg viewBox="0 0 240 64" aria-hidden="true">
        {[14, 34, 54].map((y, i) => (
          <path key={y} pathLength={1} style={{ animationDelay: `${i * 0.9}s` }}
            d={`M6 ${y}c8-14 12 10 20 0s10-10 18 0 12 8 20-2 14 12 22 2 10-10 18 0 14 6 22-2 12 12 20 2 10-8 18 0${i < 2 ? ' 12 8 20-2 12 10 22 2' : ''}`} />
        ))}
      </svg>
      <p role="status">{update ? 'Your notes are being updated. You can read the old ones until then.' : 'Your notes are being written.'}</p>
      <p>This takes a minute or two. You don’t have to wait here.</p>
    </div>
  );
}

function Page({ course, notes, madeAt }: { course: string; notes: NonNullable<RevisionNotes['notes']>; madeAt: string | null }) {
  return (
    <article className={styles.lent} aria-label="Your notes">
      <svg className={styles.clip} viewBox="0 0 28 72" aria-hidden="true"><path d="M20 18v34a7 7 0 0 1-14 0V14a5 5 0 0 1 10 0v34a2 2 0 0 1-4 0V20" /></svg>
      <p className={styles.date}>{friendlyDate(madeAt)}</p>
      {notes.sections.map((section, s) => (
        <section key={section.title} aria-labelledby={`notes-${s}`}>
          <h2 id={`notes-${s}`}>{section.title}</h2>
          {section.paragraphs.map((p, i) => (
            <div key={i} className={styles.paragraph}>
              <p><StudyText text={p.text} /></p>
              <SourceLink course={course} source={p.source} id={`${s}-${i}`} about={section.title} />
            </div>
          ))}
          {section.pages.length > 0 && (
            <div className={styles.paragraph}>
              <p>This is best read in your course notes. It couldn’t be summed up reliably.</p>
              <div className={styles.pages}>{section.pages.map((p, i) => <SourceLink key={i} course={course} source={p} id={`${s}-p${i}`} about={section.title} />)}</div>
            </div>
          )}
        </section>
      ))}
      <footer>Written by AI from your course notes{notes.summary ? '' : ' and your mistakes'}. If something looks odd, the linked page is right.</footer>
    </article>
  );
}
