"use client";

import React, { use, useMemo, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Plus, Trash2 } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import Badge from '@/app/components/Badge';
import Modal from '@/app/components/Modal';
import { useToast } from '@/app/components/ToastContext';
import { ingestionApi } from '@/lib/api/ingestion';
import type { CurriculumDraftPayload, DraftModule, DraftTopic } from '@/lib/api/types';
import styles from './ReviewCurriculum.module.css';

const splitList = (s: string) => s.split(',').map(x => x.trim()).filter(Boolean);

export default function ReviewCurriculum({ params }: { params: Promise<{ code: string }> }) {
  const { code: courseCode } = use(params);
  const router = useRouter();
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  // Faculty edits; until the first edit the fetched draft is shown as is.
  const [edited, setEdited] = useState<CurriculumDraftPayload | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState<'approve' | 'reject' | null>(null);

  const { data: draft, isLoading } = useQuery({
    queryKey: ['curriculumDraft', courseCode],
    queryFn: () => ingestionApi.getCurriculumDraft(courseCode).catch((err: any) => {
      if (err?.response?.status === 404) return null;
      throw err;
    }),
    staleTime: Infinity,
  });

  const payload = edited ?? draft?.payload ?? null;

  const topicModule = useMemo(() => {
    const map: Record<string, number> = {};
    payload?.modules.forEach(m => m.topics.forEach(t => { map[t.topic_name] = m.module_no; }));
    return map;
  }, [payload]);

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
    if (patch.topic_name !== undefined && patch.topic_name !== old.topic_name) {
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
    p.outcomes.forEach(o => { o.topic_names = o.topic_names.filter(n => n !== name); });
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
    showToast(message, 'success');
    router.push(`/faculty/course/${courseCode}`);
  };

  const run = async (action: 'save' | 'approve' | 'reject') => {
    if (!draft || !payload) return;
    setBusy(true);
    setConfirm(null);
    try {
      if (action === 'save') {
        const res = await ingestionApi.saveCurriculumDraft(draft.draft_id, payload);
        setEdited(res.payload);
        showToast(res.issues?.length ? `Saved (${res.issues.length} fixes applied)` : 'Draft saved', 'success');
      } else if (action === 'approve') {
        const res = await ingestionApi.approveCurriculumDraft(draft.draft_id, payload);
        done(`Curriculum approved: ${res.modules} modules, ${res.topics} topics`);
      } else {
        await ingestionApi.rejectCurriculumDraft(draft.draft_id);
        done('Draft rejected; the live curriculum is unchanged');
      }
    } catch (err: any) {
      showToast(err?.response?.data?.detail || 'Request failed', 'error');
    } finally {
      setBusy(false);
    }
  };

  const breadcrumbs = [
    { label: 'Courses', href: '/faculty/dashboard' },
    { label: courseCode, href: `/faculty/course/${courseCode}` },
    { label: 'Review curriculum' },
  ];

  return (
    <AppShell navRole="faculty" activeNavKey="courses" breadcrumbs={breadcrumbs}>
      <div className={styles.container}>
        <header>
          <h1 className={styles.pageTitle}>Review curriculum draft</h1>
          <p className={styles.subtitle}>
            Check the modules, topics and course-outcome mapping extracted from the syllabus. Nothing is visible to
            students until you approve it.
          </p>
        </header>

        {isLoading && <p className={styles.empty}>Loading…</p>}
        {!isLoading && !draft && (
          <p className={styles.empty}>
            No draft is waiting for review. <Link href={`/faculty/course/${courseCode}`}>Back to the course</Link>
          </p>
        )}

        {draft && payload && (
          <>
            <div className={styles.row}>
              <Badge variant="solid" color={payload.method === 'llm_fallback' ? 'error' : 'secondary'}>
                {payload.method === 'llm_fallback' ? 'AI fallback: review carefully' : 'Parsed from syllabus layout'}
              </Badge>
              <span className={styles.subtitle}>
                {draft.doc_title}
                {payload.course?.course_code ? ` · ${payload.course.course_code}` : ''}
                {payload.course?.course_title ? ` ${payload.course.course_title}` : ''}
                {payload.total_lecture_hours ? ` · ${payload.total_lecture_hours} lecture hours` : ''}
              </span>
            </div>

            {payload.warnings?.length > 0 && (
              <div className={styles.warnings} role="status">
                Notes from extraction:
                <ul>{payload.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>
              </div>
            )}

            <section>
              <h2 className={styles.sectionTitle}>Modules and topics</h2>
              <div className={styles.list}>
                {payload.modules.map((m, mi) => (
                  <div key={m.module_no} className={styles.card}>
                    <div className={styles.row}>
                      <span className={styles.moduleNo}>Module {m.module_no}</span>
                      <input className={styles.input} value={m.title} aria-label={`Module ${m.module_no} title`}
                        onChange={e => updateModule(mi, { title: e.target.value })} />
                      <input className={`${styles.input} ${styles.hours}`} type="number" min={0}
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
                              <input className={styles.input} value={t.topic_name} placeholder="Topic name"
                                aria-label="Topic name" onChange={e => updateTopic(mi, ti, { topic_name: e.target.value })} />
                              <button className={styles.iconBtn} aria-label={`Remove ${t.topic_name}`}
                                onClick={() => removeTopic(mi, ti)}>
                                <Trash2 size={16} />
                              </button>
                            </div>
                            <input className={styles.input} value={t.subtopics.join(', ')} placeholder="Subtopics, comma separated"
                              aria-label="Subtopics" onChange={e => updateTopic(mi, ti, { subtopics: splitList(e.target.value) })} />
                            {t.source_quote && <span className={styles.quote}>Syllabus: &ldquo;{t.source_quote}&rdquo;</span>}
                          </div>
                        ))}
                        <button className={styles.linkBtn} onClick={() => addTopic(mi)}>
                          <Plus size={14} style={{ verticalAlign: 'middle' }} /> Add topic
                        </button>
                      </>
                    )}
                  </div>
                ))}
              </div>
            </section>

            <section>
              <h2 className={styles.sectionTitle}>Course outcomes</h2>
              <p className={styles.subtitle} style={{ marginBottom: 'var(--space-3)' }}>
                Each outcome is pre-mapped by text similarity to the modules and topics it covers. Adjust as needed.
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
              <button className={`${styles.btn} ${styles.btnDanger}`} disabled={busy} onClick={() => setConfirm('reject')}>Reject</button>
              <button className={styles.btn} disabled={busy} onClick={() => run('save')}>Save draft</button>
              <button className={`${styles.btn} ${styles.btnPrimary}`} disabled={busy} onClick={() => setConfirm('approve')}>Approve</button>
            </div>
          </>
        )}
      </div>

      <Modal
        isOpen={confirm !== null}
        onClose={() => setConfirm(null)}
        title={confirm === 'approve' ? 'Approve curriculum' : 'Reject draft'}
        footer={
          <>
            <button className={styles.btn} onClick={() => setConfirm(null)}>Cancel</button>
            <button className={`${styles.btn} ${confirm === 'approve' ? styles.btnPrimary : styles.btnDanger}`}
              onClick={() => confirm && run(confirm)}>
              {confirm === 'approve' ? 'Approve' : 'Reject'}
            </button>
          </>
        }
      >
        <p className={styles.modalText}>
          {confirm === 'approve'
            ? 'These modules, topics and outcome mappings replace the live curriculum and become visible to enrolled students.'
            : 'The draft is deleted. The live curriculum stays as it is.'}
        </p>
      </Modal>
    </AppShell>
  );
}
