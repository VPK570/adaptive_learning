"use client";

import React, { useState, useCallback, use } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useRouter } from 'next/navigation';
import Link from 'next/link';
import { FileText, Trash2, ShieldAlert } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import Dropzone from '@/app/components/Dropzone';
import Badge from '@/app/components/Badge';
import Modal from '@/app/components/Modal';
import CurriculumView from '@/app/components/CurriculumView';
import { useToast } from '@/app/components/ToastContext';
import { ingestionApi } from '@/lib/api/ingestion';
import { coursesApi } from '@/lib/api/courses';
import { BookOpen, ClipboardCheck } from 'lucide-react';
import GuardrailLogPanel from './GuardrailLogPanel';
import styles from './UploadMaterials.module.css';

interface UploadFile {
  id: number;
  name: string;
  status: 'uploading' | 'processing' | 'error';
  size: string;
  progress: number;
  taskId?: string;
  stage?: string;
  error?: string;
}

interface TaskProgress {
  stage?: string;
  percent?: number;
  message?: string;
  images_done?: number;
  images_total?: number;
}

// The backend sends a human-readable `message` with each stage; the switch is
// only a fallback for workers that predate it.
function progressLabel(p: TaskProgress): string {
  if (p.message) return p.message;
  switch (p.stage) {
    case 'extracting': return 'Extracting…';
    case 'classifying': return 'Classifying topics…';
    case 'text': return 'Embedding text…';
    case 'images': return `Embedding images ${p.images_done ?? 0}/${p.images_total ?? 0}`;
    case 'finalizing': return 'Finalizing…';
    default: return 'Processing…';
  }
}

const POLL_INTERVAL_MS = 2000;
// Transient network errors are tolerated; this many in a row ends tracking.
const MAX_POLL_ERRORS = 3;

interface TopicAnalysis {
  topics: { topic_name: string; chunk_count: number; coverage_pct: number; page_min: number; page_max: number; depth: string }[];
  module_coverage: { module: string; topics_total: number; topics_covered: number; coverage_pct: number }[];
  extra_topics: { name: string; page_range: number[]; description: string }[];
  total_chunks: number;
  uncategorized_chunks: number;
}

export default function UploadMaterials({ params }: { params: Promise<{ code: string }> }) {
  const router = useRouter();
  const { code: courseCode } = use(params);
  const [uploadingFiles, setUploadingFiles] = useState<UploadFile[]>([]);
  const [batchTotal, setBatchTotal] = useState(0);
  const [batchDone, setBatchDone] = useState(0);
  const [deletingFilename, setDeletingFilename] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<'materials' | 'curriculum' | 'guardrails'>('materials');
  const [selectedTopic, setSelectedTopic] = useState('');
  const [topicAnalysis, setTopicAnalysis] = useState<TopicAnalysis | null>(null);
  const [analysisDocId, setAnalysisDocId] = useState<number | null>(null);
  // A course holds one curriculum; a second upload asks before replacing it.
  const [pendingReplace, setPendingReplace] = useState<File | null>(null);

  const queryClient = useQueryClient();
  const { showToast } = useToast();

  const { data: course, isLoading, isError: courseError, refetch: refetchCourse } = useQuery({
    queryKey: ['course', courseCode],
    queryFn: () => coursesApi.get(courseCode),
    staleTime: 30_000,
  });

  const { data: topics = [], isError: topicsError, refetch: refetchTopics } = useQuery({
    queryKey: ['topics', courseCode],
    queryFn: () => coursesApi.getStructuredTopics(courseCode),
    staleTime: 30_000,
  });

  const { data: curriculum } = useQuery({
    queryKey: ['curriculum', courseCode],
    queryFn: () => coursesApi.getCurriculum(courseCode),
    staleTime: 30_000,
  });

  const { data: draft } = useQuery({
    queryKey: ['curriculumDraft', courseCode],
    queryFn: () => ingestionApi.getCurriculumDraft(courseCode).catch((err: any) => {
      if (err?.response?.status === 404) return null;
      throw err;
    }),
    staleTime: 10_000,
  });

  const { data: stats, isError: statsError, refetch: refetchStats } = useQuery({
    queryKey: ['stats', courseCode],
    queryFn: () => coursesApi.getStats(courseCode),
    staleTime: 30_000,
  });

  const handleDeleteDoc = useCallback(async () => {
    if (!pendingDelete) return;
    const name = pendingDelete;
    setPendingDelete(null);
    setDeletingFilename(name);
    try {
      if (activeTab === 'materials') {
        await ingestionApi.deleteMaterial(courseCode, name);
      } else {
        await ingestionApi.deleteCurriculum(courseCode, name);
      }
      queryClient.invalidateQueries({ queryKey: ['stats', courseCode] });
      queryClient.invalidateQueries({ queryKey: ['topics', courseCode] });
      queryClient.invalidateQueries({ queryKey: ['curriculum', courseCode] });
      queryClient.invalidateQueries({ queryKey: ['curriculumDraft', courseCode] });
      showToast('Document deleted', 'success');
    } catch {
      showToast('Failed to delete document', 'error');
    } finally {
      setDeletingFilename(null);
    }
  }, [pendingDelete, courseCode, activeTab, queryClient, showToast]);

  const updateFile = useCallback((fileId: number, patch: Partial<UploadFile>) => {
    setUploadingFiles(prev => prev.map(f => (f.id === fileId ? { ...f, ...patch } : f)));
  }, []);

  const failFile = useCallback((fileId: number, error: string) => {
    setBatchDone(n => n + 1);
    updateFile(fileId, { status: 'error', progress: 0, stage: undefined, error });
  }, [updateFile]);

  // Poll one ingestion task until it reaches a terminal state.
  const trackTask = useCallback((fileId: number, taskId: string, onSuccess?: (result: Record<string, any>) => void) => {
    updateFile(fileId, { status: 'processing', progress: 0, stage: 'Queued…', taskId });
    let settled = false;
    let errors = 0;
    const finish = () => { settled = true; clearInterval(poll); };
    const poll = setInterval(async () => {
      if (settled) return;
      let result;
      try {
        result = await ingestionApi.pollTask(taskId);
        errors = 0;
      } catch (err: any) {
        if (settled) return;
        errors += 1;
        if (err?.response?.status === 404 || errors >= MAX_POLL_ERRORS) {
          finish();
          failFile(fileId, err?.response?.status === 404 ? 'Task not found' : 'Lost contact with the server');
        }
        return;
      }
      if (settled) return;
      if (result.progress) {
        updateFile(fileId, { progress: result.progress.percent ?? 0, stage: progressLabel(result.progress) });
      }
      if (result.status === 'SUCCESS') {
        finish();
        setBatchDone(n => n + 1);
        if (result.result?.status === 'already_ingested') {
          showToast('Already uploaded: no changes', 'info');
        }
        onSuccess?.(result.result ?? {});
        queryClient.invalidateQueries({ queryKey: ['stats', courseCode] });
        queryClient.invalidateQueries({ queryKey: ['topics', courseCode] });
        setUploadingFiles(prev => prev.filter(f => f.id !== fileId));
      } else if (result.status === 'FAILURE' || result.status === 'REVOKED' || result.status === 'EXPIRED') {
        finish();
        failFile(fileId, result.error || (result.status === 'REVOKED' ? 'Cancelled' : 'Processing failed'));
      }
    }, POLL_INTERVAL_MS);
  }, [courseCode, queryClient, showToast, updateFile, failFile]);

  const startUploads = useCallback((
    newFiles: File[],
    upload: typeof ingestionApi.ingestPdf,
    onSuccess?: (fileId: number, result: Record<string, any>) => void,
  ) => {
    setBatchTotal(prev => prev + newFiles.length);
    newFiles.forEach(file => {
      const fileId = Date.now() + Math.random();
      const entry: UploadFile = {
        id: fileId,
        name: file.name,
        status: 'uploading',
        size: `${(file.size / (1024 * 1024)).toFixed(1)} MB`,
        progress: 0,
      };
      setUploadingFiles(prev => [...prev, entry]);

      upload(file, courseCode, selectedTopic, pct => updateFile(fileId, { progress: pct }))
        .then((data: { task_id: string; status: string }) => {
          trackTask(fileId, data.task_id, onSuccess && (result => onSuccess(fileId, result)));
        })
        .catch((err: any) => {
          failFile(fileId, err?.response?.data?.detail || 'Upload failed');
        });
    });
  }, [courseCode, selectedTopic, trackTask, updateFile, failFile]);

  const handleDrop = useCallback((newFiles: File[]) => {
    startUploads(newFiles, ingestionApi.ingestPdf, (fileId, result) => {
      if (result.topic_analysis) {
        setTopicAnalysis(result.topic_analysis);
        setAnalysisDocId(fileId);
      }
    });
  }, [startUploads]);

  const onCurriculumIngested = useCallback(() => {
    queryClient.invalidateQueries({ queryKey: ['curriculumDraft', courseCode] });
    showToast('Curriculum extracted: review the draft before it goes live', 'success');
  }, [courseCode, queryClient, showToast]);

  // POST answers 409 when the course already has a curriculum: ask before replacing.
  const uploadOrAskReplace = useCallback<typeof ingestionApi.uploadCurriculum>(
    (file, code, topic, onProgress) =>
      ingestionApi.uploadCurriculum(file, code, topic, onProgress).catch((err: any) => {
        if (err?.response?.status === 409) {
          setPendingReplace(file);
          err.response.data = { detail: 'This course already has a curriculum' };
        }
        throw err;
      }),
    [],
  );

  const handleCurriculumDrop = useCallback((newFiles: File[]) => {
    // One curriculum per course: only the first file is used.
    startUploads(newFiles.slice(0, 1), uploadOrAskReplace, onCurriculumIngested);
  }, [startUploads, uploadOrAskReplace, onCurriculumIngested]);

  const confirmReplace = useCallback(() => {
    if (!pendingReplace) return;
    const file = pendingReplace;
    setPendingReplace(null);
    setUploadingFiles(prev => prev.filter(f => !(f.status === 'error' && f.name === file.name)));
    startUploads([file], ingestionApi.replaceCurriculum, onCurriculumIngested);
  }, [pendingReplace, startUploads, onCurriculumIngested]);

  const tabs = [
    { key: 'materials', label: 'Materials' },
    { key: 'curriculum', label: 'Curriculum' },
    { key: 'guardrails', label: 'Guardrail log' },
  ];

  const statusVariant: Record<string, 'solid' | 'pulse'> = {
    uploading: 'pulse', processing: 'pulse', error: 'solid',
  };
  const statusColor: Record<string, string> = {
    uploading: 'primary', processing: 'primary', error: 'error',
  };
  const statusLabel: Record<string, string> = {
    uploading: 'Uploading', processing: 'Processing...', error: 'Failed',
  };

  const batchPercent = batchTotal > 0
    ? Math.min(100, Math.round((batchDone * 100 + uploadingFiles.reduce((sum, f) => sum + (f.progress || 0), 0)) / batchTotal))
    : 0;
  const batchFailed = uploadingFiles.filter(f => f.status === 'error').length;

  return (
    <AppShell
      navRole="faculty"
      activeNavKey="courses"
      topBarVariant="tabs"
      tabs={tabs}
      activeTab={activeTab}
      onTabChange={(tab: string) => setActiveTab(tab as 'materials' | 'curriculum' | 'guardrails')}
    >
      <div className={styles.container}>
        <header className={styles.header}>
          <h1 className={styles.pageTitle}>
            {activeTab === 'materials' ? 'Upload Materials' : activeTab === 'curriculum' ? 'Upload Curriculum' : 'Guardrail Log'}
          </h1>
          <p className={styles.pageSubtitle}>
            {activeTab === 'materials'
              ? `Upload PDF reading materials for ${courseCode}. Files are automatically processed and indexed for the AI knowledge base.`
              : activeTab === 'curriculum'
                ? `Upload the curriculum/syllabus PDF for ${courseCode}. Topics will be extracted and used for scope detection and analytics.`
                : `Questions the AI tutor refused or answered beyond the course materials in ${courseCode}.`}
          </p>
        </header>

        {activeTab === 'guardrails' ? (
          <GuardrailLogPanel courseCode={courseCode} />
        ) : (
        <div className={styles.layout}>
          <div className={styles.leftPanel}>
            {topics.length > 0 ? (
              <div className={styles.topicFilter}>
                <label className={styles.topicLabel}>
                  Topic:
                </label>
                <select
                  className={styles.topicSelect}
                  value={selectedTopic}
                  onChange={e => setSelectedTopic(e.target.value)}
                >
                  <option value="">-- Auto-detect / General --</option>
                  {topics.map(t => (
                    <option key={t.topic_name} value={t.topic_name}>{t.topic_name}</option>
                  ))}
                </select>
              </div>
            ) : (
              <div className={styles.topicHint}>
                Upload a curriculum PDF to enable topic tagging for materials.
              </div>
            )}
            <Dropzone onDrop={activeTab === 'materials' ? handleDrop : handleCurriculumDrop} />

            {uploadingFiles.length > 0 && (
              <div className={styles.uploadQueue}>
                {batchTotal > 0 && (
                  <div style={{ marginBottom: 'var(--space-3)' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', font: 'var(--text-label-md)', color: 'var(--color-on-surface-variant)', marginBottom: 4 }}>
                      <span>
                        Batch: {batchDone}/{batchTotal} done · {batchPercent}%
                        {batchFailed > 0 ? ` (+${batchFailed} failed)` : ''}
                      </span>
                    </div>
                    <div className={styles.queueProgress}>
                      <div className={styles.queueProgressFill} style={{ width: `${batchPercent}%` }} />
                    </div>
                  </div>
                )}
                <h3 className={styles.sectionTitle}>Upload Queue ({uploadingFiles.length})</h3>
                {uploadingFiles.map(f => (
                  <div key={f.id} className={styles.queueItem}>
                    <FileText size={24} style={{ color: 'var(--color-on-surface-variant)' }} />
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
                        <span className={styles.queueItemName}>{f.name}</span>
                        <span className={styles.queueItemSize}>{f.size}</span>
                      </div>
                      <div className={styles.queueProgress}>
                        <div className={styles.queueProgressFill} style={{ width: `${f.progress}%` }} />
                      </div>
                      {f.status === 'error' && f.error ? (
                        <span className={styles.queueItemSize} role="alert" style={{ display: 'block', marginTop: 2, color: 'var(--color-error)' }}>{f.error}</span>
                      ) : f.stage && (
                        <span className={styles.queueItemSize} style={{ display: 'block', marginTop: 2 }}>{f.stage}</span>
                      )}
                    </div>
                    <Badge variant={statusVariant[f.status]} color={statusColor[f.status]}>
                      {f.status === 'error' ? statusLabel[f.status] : `${f.progress}%`}
                    </Badge>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className={styles.rightPanel}>
            <h3 className={styles.sectionTitle}>
              {activeTab === 'materials' ? 'Course Materials' : 'Curriculum Files'}
            </h3>
            {isLoading ? (
              <div className={styles.loadingContainer}>
                <div className={styles.spinner} />
              </div>
            ) : null}
            {courseError || topicsError || statsError ? (
              <div role="alert" style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', color: 'var(--color-error)', padding: 'var(--space-3) 0' }}>
                <span>Some course data could not be loaded.</span>
                <button
                  type="button"
                  style={{ padding: 'var(--space-1) var(--space-3)', borderRadius: 'var(--radius-md)', border: '1px solid var(--color-outline-variant)', background: 'transparent', color: 'var(--color-on-surface)', cursor: 'pointer' }}
                  onClick={() => {
                    if (courseError) refetchCourse();
                    if (topicsError) refetchTopics();
                    if (statsError) refetchStats();
                  }}
                >
                  Retry
                </button>
              </div>
            ) : null}

            {activeTab === 'materials' && (
              <>
                <div className={styles.docList}>
                  {stats?.documents?.length > 0 ? (
                    stats.documents.map((doc, i) => (
                      <div key={i} className={styles.docItem}>
                        <div className={styles.docIcon}>
                          <FileText size={20} />
                        </div>
                        <div className={styles.docInfo}>
                          <span className={styles.docName}>{doc.name}</span>
                          {doc.flagged && (
                            <div className={styles.flagWarning}>
                              <ShieldAlert size={16} />
                              <span>
                                Contains instruction-like text
                                {doc.flag_reasons?.[0]?.page ? ` (e.g. page ${doc.flag_reasons[0].page})` : ''}.
                                It is still used, but the tutor treats it as data only. Review the file.
                              </span>
                            </div>
                          )}
                        </div>
                        <button
                          className={styles.deleteBtn}
                          onClick={() => setPendingDelete(doc.name)}
                          disabled={deletingFilename === doc.name}
                        >
                          <Trash2 size={16} />
                        </button>
                      </div>
                    ))
                  ) : (
                    <div className={styles.emptyDocs}>
                      <p style={{ font: 'var(--text-body-md)', color: 'var(--color-on-surface-variant)', textAlign: 'center' }}>
                        No materials uploaded yet.
                      </p>
                    </div>
                  )}
                </div>
                {topicAnalysis && analysisDocId && (
                  <div style={{ marginTop: 'var(--space-6)' }}>
                    <h3 className={styles.sectionTitle}>Topic Analysis</h3>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
                      {topicAnalysis.topics.map((t, i) => (
                        <div key={i} className={styles.topicCard}>
                          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
                            <span className={styles.topicName}>{t.topic_name}</span>
                            <span style={{ font: 'var(--text-body-sm)', color: 'var(--color-on-surface-variant)' }}>{t.coverage_pct}%</span>
                          </div>
                          <div style={{ height: 8, background: 'var(--color-surface-container-high)', borderRadius: 4, overflow: 'hidden', marginBottom: 4 }}>
                            <div style={{ height: '100%', width: `${Math.min(t.coverage_pct, 100)}%`, background: 'var(--color-primary)', borderRadius: 4, transition: 'width 0.3s' }} />
                          </div>
                          <div style={{ display: 'flex', gap: 'var(--space-3)', font: 'var(--text-body-sm)', color: 'var(--color-on-surface-variant)' }}>
                            <span>p.{t.page_min}-{t.page_max}</span>
                            <span>{t.depth}</span>
                            <span>{t.chunk_count} chunks</span>
                          </div>
                        </div>
                      ))}
                    </div>
                    {topicAnalysis.module_coverage?.length > 0 && (
                      <div style={{ marginTop: 'var(--space-4)' }}>
                        <h4 style={{ font: 'var(--text-label-md)', marginBottom: 'var(--space-2)' }}>Module Coverage</h4>
                        {topicAnalysis.module_coverage.map((m, i) => (
                          <div key={i} style={{ display: 'flex', justifyContent: 'space-between', font: 'var(--text-body-sm)', padding: 'var(--space-1) 0' }}>
                            <span>{m.module}</span>
                            <span>{m.topics_covered}/{m.topics_total} topics ({m.coverage_pct}%)</span>
                          </div>
                        ))}
                      </div>
                    )}
                    {topicAnalysis.extra_topics?.length > 0 && (
                      <div style={{ marginTop: 'var(--space-4)' }}>
                        <h4 style={{ font: 'var(--text-label-md)', marginBottom: 'var(--space-2)' }}>Extra Topics Found</h4>
                        {topicAnalysis.extra_topics.map((e, i) => (
                          <div key={i} style={{ font: 'var(--text-body-sm)', padding: 'var(--space-1) 0' }}>
                            {e.name} (p.{e.page_range[0]}-{e.page_range[1]})
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </>
            )}

            {activeTab === 'curriculum' && (
              <>
                {stats?.curriculum_docs?.length > 0 && (
                  <div className={styles.docList} style={{ marginBottom: 'var(--space-6)' }}>
                    {stats.curriculum_docs.map((doc, i) => (
                      <div key={i} className={styles.docItem}>
                        <div className={styles.docIcon}>
                          <FileText size={20} />
                        </div>
                        <div className={styles.docInfo}>
                          <span className={styles.docName}>{doc.name}</span>
                          {doc.flagged && (
                            <div className={styles.flagWarning}>
                              <ShieldAlert size={16} />
                              <span>Contains instruction-like text. Still used as data only; review the file.</span>
                            </div>
                          )}
                        </div>
                        <button
                          className={styles.deleteBtn}
                          onClick={() => setPendingDelete(doc.name)}
                          disabled={deletingFilename === doc.name}
                        >
                          <Trash2 size={16} />
                        </button>
                      </div>
                    ))}
                  </div>
                )}
                {draft && (
                  <div className={styles.topicCard} style={{ marginBottom: 'var(--space-4)', borderColor: 'var(--color-primary)' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
                      <span className={styles.topicName}>
                        <ClipboardCheck size={16} style={{ marginRight: 6, verticalAlign: 'middle' }} />
                        Draft waiting for review
                      </span>
                      <Link href={`/faculty/course/${courseCode}/curriculum`} className={styles.reviewLink}>Review draft</Link>
                    </div>
                    <p style={{ font: 'var(--text-body-sm)', color: 'var(--color-on-surface-variant)', margin: '6px 0 0' }}>
                      {draft.payload.modules.length} modules, {draft.payload.modules.reduce((n, m) => n + m.topics.length, 0)} topics, {draft.payload.outcomes.length} course outcomes
                      {draft.method === 'llm_fallback' ? ' · extracted by the AI fallback, check carefully' : ''}.
                      Students see it only after you approve it.
                    </p>
                  </div>
                )}
                <div style={{ marginTop: 'var(--space-6)' }}>
                  <h3 className={styles.sectionTitle}>
                    <BookOpen size={18} style={{ marginRight: 6, verticalAlign: 'middle' }} />
                    Approved curriculum
                  </h3>
                  {curriculum?.has_curriculum ? (
                    <CurriculumView curriculum={curriculum} />
                  ) : (
                    <p style={{ font: 'var(--text-body-md)', color: 'var(--color-on-surface-variant)', textAlign: 'center', padding: 'var(--space-4)' }}>
                      No approved curriculum yet. Upload the syllabus, then review and approve the extracted draft.
                    </p>
                  )}
                </div>
              </>
            )}
          </div>
        </div>
        )}
      </div>

      <Modal
        isOpen={pendingReplace !== null}
        onClose={() => setPendingReplace(null)}
        title="Replace curriculum"
        footer={
          <>
            <button className={styles.modalCancel} onClick={() => setPendingReplace(null)}>Cancel</button>
            <button className={styles.modalConfirm} onClick={confirmReplace}>Replace</button>
          </>
        }
      >
        <p className={styles.modalText}>
          {courseCode} already has a curriculum. Replace it with &ldquo;{pendingReplace?.name}&rdquo;? The old syllabus
          file is removed now; the current modules and topics stay live until you approve the new draft.
        </p>
      </Modal>

      <Modal
        isOpen={pendingDelete !== null}
        onClose={() => setPendingDelete(null)}
        title="Delete document"
        footer={
          <>
            <button className={styles.modalCancel} onClick={() => setPendingDelete(null)}>Cancel</button>
            <button className={styles.modalConfirm} onClick={handleDeleteDoc}>Delete</button>
          </>
        }
      >
        <p className={styles.modalText}>
          Delete &ldquo;{pendingDelete}&rdquo;? This will remove all related chunks and embeddings.
        </p>
      </Modal>
    </AppShell>
  );
}
