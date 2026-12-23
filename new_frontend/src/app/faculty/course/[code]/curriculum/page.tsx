"use client";

import React, { use, useEffect, useMemo, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus, Trash2 } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import { Button, ButtonLink, Empty, Loading, Notice, PageHead } from '@/app/components/ui';
import Modal from '@/app/components/Modal';
import { useToast } from '@/app/components/ToastContext';
import { ingestionApi } from '@/lib/api/ingestion';
import { getErrorMessage } from '@/lib/errors';
import type { CurriculumDraft, CurriculumDraftPayload, DraftModule, DraftTopic } from '@/lib/api/types';
import styles from './ReviewCurriculum.module.css';

const splitList = (s: string) => s.split(',').map(x => x.trim()).filter(Boolean);

/**
 * Text input that hands over its value when the field is left. Saving on every keystroke broke
 * two things: a comma or trailing space in the subtopics list was stripped as it was typed, and a
 * topic name passing through another topic's name took over that topic's outcome links.
 */
function DeferredInput({ value, onCommit, ...rest }: {
  value: string;
  onCommit: (value: string) => void;
} & Omit<React.InputHTMLAttributes<HTMLInputElement>, 'value' | 'onChange' | 'onBlur'>) {
  const [text, setText] = useState<string | null>(null);
  return (
    <input
      {...rest}
      value={text ?? value}
      onChange={e => setText(e.target.value)}
      onBlur={() => {
        if (text !== null && text !== value) onCommit(text);
        setText(null);
      }}
    />
  );
}

/** Blank and repeated topic names: the backend drops both on save. */
function topicNameProblems(payload: CurriculumDraftPayload | null): { blank: number; repeated: string[] } {
  const seen = new Set<string>();
  const repeated = new Set<string>();
  let blank = 0;
  payload?.modules.filter(m => m.assessable).forEach(m => m.topics.forEach(t => {
    const name = t.topic_name.trim();
    if (!name) blank += 1;
    else if (seen.has(name.toLowerCase())) repeated.add(name);
    seen.add(name.toLowerCase());
  }));
  return { blank, repeated: [...repeated] };
}

export default function ReviewCurriculum({ params }: { params: Promise<{ code: string }> }) {
  const { code: courseCode } = use(params);
  const router = useRouter();
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  // Faculty edits; until the first edit the fetched draft is shown as is.
  const [edited, setEdited] = useState<CurriculumDraftPayload | null>(null);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const [confirm, setConfirm] = useState<'approve' | 'reject' | null>(null);

  const { data: draft, isLoading, isError, error, isFetching, refetch } = useQuery({
    queryKey: ['curriculumDraft', courseCode],
    queryFn: () => ingestionApi.getCurriculumDraft(courseCode).catch((err: any) => {
      if (err?.response?.status === 404) return null;
      throw err;
    }),
    staleTime: Infinity,
  });

  const dirty = edited !== null;
  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty]);

  const payload = edited ?? draft?.payload ?? null;

  const topicModule = useMemo(() => {
    const map: Record<string, number> = {};
    payload?.modules.forEach(m => m.topics.forEach(t => { map[t.topic_name] = m.module_no; }));
    return map;
  }, [payload]);

  const nameProblems = topicNameProblems(payload);

  const update = (fn: (p: CurriculumDraftPayload) => void) => {
    setEdited(prev => {
      const base = prev ?? draft?.payload;
      if (!base) return null;
      const next = structuredClone(base);
      fn(next);
      return next;
    });
  };

  const updateModule = (mi: number, patch: Partial<DraftModule>) => update(p => {
    p.modules[mi] = { ...p.modules[mi], ...patch };
  });

  const updateTopic = (mi: number, ti: number, patch: Partial<DraftTopic>) => update(p => {
    const old = p.modules[mi].topics[ti];
    const next = { ...old, ...patch, method: 'faculty' };
    p.modules[mi].topics[ti] = next;
    if (patch.topic_name !== undefined && patch.topic_name !== old.topic_name
      && !p.modules.some(m => m.topics.some(t => t.topic_name === old.topic_name))) {
      // Keep CO links and prerequisites pointing at the renamed topic.
      p.outcomes.forEach(o => { o.topic_names = o.topic_names.map(n => (n === old.topic_name ? next.topic_name : n)); });
      p.modules.forEach(m => m.topics.forEach(t => {
        t.prerequisites = t.prerequisites.map(n => (n === old.topic_name ? next.topic_name : n));
      }));
    }
  });

  const removeTopic = (mi: number, ti: number) => update(p => {
    const name = p.modules[mi].topics[ti].topic_name;
    p.modules[mi].topics.splice(ti, 1);
    // Links are by name: keep them if another topic still has this one.
    if (p.modules.some(m => m.topics.some(t => t.topic_name === name))) return;
    p.outcomes.forEach(o => { o.topic_names = o.topic_names.filter(n => n !== name); });
    p.modules.forEach(m => m.topics.forEach(t => { t.prerequisites = t.prerequisites.filter(n => n !== name); }));
  });

  const addTopic = (mi: number) => update(p => {
    p.modules[mi].topics.push({ topic_name: '', subtopics: [], prerequisites: [], source_quote: '', method: 'faculty' });
  });

  const toggleCoModule = (ci: number, moduleNo: number) => update(p => {
    const o = p.outcomes[ci];
    if (o.module_nos.includes(moduleNo)) {
      o.module_nos = o.module_nos.filter(n => n !== moduleNo);
      o.topic_names = o.topic_names.filter(n => topicModule[n] !== moduleNo);
    } else {
      o.module_nos = [...o.module_nos, moduleNo].sort((a, b) => a - b);
    }
  });

  const toggleCoTopic = (ci: number, name: string) => update(p => {
    const o = p.outcomes[ci];
    o.topic_names = o.topic_names.includes(name) ? o.topic_names.filter(n => n !== name) : [...o.topic_names, name];
  });

  const done = (message: string) => {
    queryClient.invalidateQueries({ queryKey: ['curriculumDraft', courseCode] });
    queryClient.invalidateQueries({ queryKey: ['curriculum', courseCode] });
    queryClient.invalidateQueries({ queryKey: ['topics', courseCode] });
    queryClient.invalidateQueries({ queryKey: ['stats', courseCode] });
    queryClient.invalidateQueries({ queryKey: ['analytics', courseCode] });
    showToast(message, 'success');
    router.push(`/faculty/course/${encodeURIComponent(courseCode)}?tab=curriculum`);
  };

  const run = async (action: 'save' | 'approve' | 'reject') => {
    if (!draft || !payload || inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setConfirm(null);
    try {
      if (action === 'save') {
        const res = await ingestionApi.saveCurriculumDraft(draft.draft_id, payload);
        // Keep the cached draft in step, or coming back to this page shows the version before the save.
        queryClient.setQueryData<CurriculumDraft | null>(['curriculumDraft', courseCode],
          prev => (prev ? { ...prev, payload: res.payload } : prev));
        // Edits typed while the save was running stay, still unsaved.
        setEdited(prev => (prev === edited ? null : prev));
        showToast(res.issues?.length ? `Saved (${res.issues.length} fixes applied)` : 'Draft saved', 'success');
      } else if (action === 'approve') {
        const res = await ingestionApi.approveCurriculumDraft(draft.draft_id, payload);
        done(`Approved ${res.modules} modules and ${res.topics} topics`);
      } else {
        await ingestionApi.rejectCurriculumDraft(draft.draft_id);
        done('Draft rejected');
      }
    } catch (err) {
      showToast(getErrorMessage(err, 'Request failed'), 'error');
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  };

  return (
    <AppShell role="faculty" nav="home" back={{ href: `/faculty/course/${encodeURIComponent(courseCode)}?tab=curriculum`, label: 'Back to the course' }}>
      <PageHead title="Review the syllabus">
        Check what was read from the PDF. Students see nothing until you approve it.
      </PageHead>

        {isLoading && <Loading label="Loading the draft" lines={8} />}
        {isError && !draft && (
          <Notice onRetry={() => refetch()} retrying={isFetching}>{getErrorMessage(error, 'Couldn’t load the draft.')}</Notice>
        )}
        {!isLoading && !isError && !draft && (
          <Empty title="Nothing to review" action={<ButtonLink href={`/faculty/course/${encodeURIComponent(courseCode)}?tab=curriculum`}>Back to the course</ButtonLink>}>
            Drafts show up here after you upload a syllabus.
          </Empty>
        )}

        {draft && payload && (
          <>
            <p className={styles.subtitle}>
              From {draft.doc_title}{payload.total_lecture_hours ? `, ${payload.total_lecture_hours} lecture hours` : ''}.
            </p>
            {payload.method === 'llm_fallback' && <Notice tone="warn">The layout wasn’t recognised, so the AI read this one. Check every module.</Notice>}
            {payload.warnings?.length > 0 && (
              <Notice tone="warn">
                <ul className={styles.warnings}>{payload.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>
              </Notice>
            )}

            <section>
              <h2 className={styles.sectionTitle}>Modules and topics</h2>
              <div className={styles.list}>
                {payload.modules.map((m, mi) => (
                  <div key={m.module_no} className={styles.card}>
                    <div className={styles.row}>
                      <span className={styles.moduleNo}>Module {m.module_no}</span>
                      <input value={m.title} aria-label={`Module ${m.module_no} title`}
                        onChange={e => updateModule(mi, { title: e.target.value })} />
                      <input className={styles.hours} type="number" min={0}
                        aria-label={`Module ${m.module_no} hours`} value={m.hours ?? ''}
                        onChange={e => updateModule(mi, { hours: e.target.value === '' ? null : Number(e.target.value) })} />
                      <span className={styles.check}>hours</span>
                      <label className={styles.check}>
                        <input type="checkbox" checked={m.assessable}
                          onChange={e => updateModule(mi, { assessable: e.target.checked })} />
                        Assessed
                      </label>
                    </div>
                    {!m.assessable ? (
                      <p className={styles.quote}>Not assessed (e.g. guest lectures): no topics.</p>
                    ) : (
                      <>
                        {m.topics.map((t, ti) => (
                          <div key={ti} className={styles.topic}>
                            <div className={styles.row}>
                              <DeferredInput value={t.topic_name} placeholder="Topic name"
                                aria-label="Topic name" onCommit={v => updateTopic(mi, ti, { topic_name: v.trim() })} />
                              <button type="button" className={styles.iconBtn} aria-label={`Remove ${t.topic_name || 'unnamed topic'}`}
                                onClick={() => removeTopic(mi, ti)}>
                                <Trash2 size={17} aria-hidden="true" />
                              </button>
                            </div>
                            <DeferredInput value={t.subtopics.join(', ')} placeholder="Subtopics, comma separated"
                              aria-label={`Subtopics of ${t.topic_name || 'unnamed topic'}`}
                              onCommit={v => updateTopic(mi, ti, { subtopics: splitList(v) })} />
                            {t.source_quote && <span className={styles.quote}>Syllabus: &ldquo;{t.source_quote}&rdquo;</span>}
                          </div>
                        ))}
                        <button type="button" className={styles.linkBtn} onClick={() => addTopic(mi)}>
                          <Plus size={16} aria-hidden="true" /> Add topic
                        </button>
                      </>
                    )}
                  </div>
                ))}
              </div>
            </section>

            <section>
              <h2 className={styles.sectionTitle}>Course outcomes</h2>
              <p className={styles.subtitle}>
                Each outcome was matched to modules and topics by comparing the wording. Fix any that are wrong.
              </p>
              <div className={styles.list}>
                {payload.outcomes.length === 0 && <p className={styles.empty}>No course outcomes were found.</p>}
                {payload.outcomes.map((o, ci) => {
                  const modScore = (n: number) => o.evidence?.modules.find(e => e.module_no === n)?.score;
                  const topScore = (n: string) => o.evidence?.topics.find(e => e.topic_name === n)?.score;
                  return (
                    <div key={o.co_no} className={styles.card}>
                      <div className={styles.coText}><strong>CO{o.co_no}.</strong> {o.text}</div>
                      <span className={styles.label}>Modules</span>
                      <div className={styles.options}>
                        {payload.modules.filter(m => m.assessable).map(m => (
                          <label key={m.module_no} className={styles.check}>
                            <input type="checkbox" checked={o.module_nos.includes(m.module_no)}
                              onChange={() => toggleCoModule(ci, m.module_no)} />
                            Module {m.module_no}: {m.title}
                            {modScore(m.module_no) !== undefined && <span className={styles.score}>{modScore(m.module_no)}</span>}
                          </label>
                        ))}
                      </div>
                      {o.module_nos.length > 0 && (
                        <>
                          <span className={styles.label}>Topics</span>
                          <div className={styles.options}>
                            {payload.modules.filter(m => o.module_nos.includes(m.module_no)).flatMap(m => m.topics)
                              .filter(t => t.topic_name.trim())
                              .map(t => (
                                <label key={t.topic_name} className={styles.check}>
                                  <input type="checkbox" checked={o.topic_names.includes(t.topic_name)}
                                    onChange={() => toggleCoTopic(ci, t.topic_name)} />
                                  {t.topic_name}
                                  {topScore(t.topic_name) !== undefined && <span className={styles.score}>{topScore(t.topic_name)}</span>}
                                </label>
                              ))}
                          </div>
                        </>
                      )}
                    </div>
                  );
                })}
              </div>
            </section>

            <div className={styles.actions}>
              {dirty && <span className={styles.subtitle}>Unsaved changes</span>}
              <Button variant="quiet" disabled={busy} onClick={() => setConfirm('reject')}>Reject draft</Button>
              <Button disabled={busy || !dirty} onClick={() => run('save')}>Save draft</Button>
              <Button variant="primary" busy={busy} disabled={busy} onClick={() => setConfirm('approve')}>Approve</Button>
            </div>
          </>
        )}

      <Modal
        isOpen={confirm !== null}
        onClose={() => setConfirm(null)}
        title={confirm === 'approve' ? 'Approve syllabus?' : 'Reject draft?'}
        footer={
          <>
            <Button onClick={() => setConfirm(null)}>Cancel</Button>
            <Button variant={confirm === 'approve' ? 'primary' : 'danger'} onClick={() => confirm && run(confirm)}>
              {confirm === 'approve' ? 'Approve' : 'Reject draft'}
            </Button>
          </>
        }
      >
        <p>
          {confirm === 'approve'
            ? 'These modules, topics and outcome mappings replace the current ones, and students see them right away.'
            : 'The draft is deleted. What students see now stays as it is.'}
        </p>
        {confirm === 'approve' && (nameProblems.blank > 0 || nameProblems.repeated.length > 0) && (
          <p role="alert">
            {nameProblems.blank > 0 && `${nameProblems.blank} topic${nameProblems.blank === 1 ? ' has' : 's have'} no name and will be dropped. `}
            {nameProblems.repeated.length > 0 && `Repeated topic names are kept once: ${nameProblems.repeated.join(', ')}.`}
          </p>
        )}
      </Modal>
    </AppShell>
  );
}
