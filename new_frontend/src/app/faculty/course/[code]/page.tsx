"use client";

import React, { useState, useCallback, useEffect, useRef, use } from 'react';
import Link from 'next/link';
import axios from 'axios';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { FileText, Trash2, RotateCcw, X, BookOpen, ClipboardCheck, ShieldAlert } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import Dropzone from '@/app/components/Dropzone';
import Badge from '@/app/components/Badge';
import Modal from '@/app/components/Modal';
import CurriculumView from '@/app/components/CurriculumView';
import Combobox from '@/app/components/Combobox';
import { useToast } from '@/app/components/ToastContext';
import { ingestionApi, MAX_UPLOAD_BYTES, type IngestTaskProgress } from '@/lib/api/ingestion';
import { coursesApi } from '@/lib/api/courses';
import type { DocumentFlagReason } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { curriculumTopicOptions } from '@/lib/topics';
import GuardrailLogPanel from './GuardrailLogPanel';
import CourseHeaderActions from './CourseHeaderActions';
import styles from './UploadMaterials.module.css';

type UploadKind = 'material' | 'curriculum';
type UploadStatus = 'uploading' | 'processing' | 'done' | 'error';
type Tab = 'materials' | 'curriculum' | 'guardrails';

interface UploadFile {
  id: string;
  name: string;
  size: string;
  kind: UploadKind;
  /** Topic tag sent with the upload ('' = auto-detect). Snapshot taken when the upload starts. */
  topic: string;
  /** Curriculum topic id of that tag (#166); the backend resolves it to the name. */
  topicId?: string;
  file: File;
  batch: number;
  status: UploadStatus;
  progress: number;
  taskId?: string;
  stage?: string;
  error?: string;
  /** True when the server may still be processing and only status checks failed; retry resumes checking. */
  pollLost?: boolean;
  duplicate?: boolean;
  /** Curriculum only: send as PUT (replace the course's existing curriculum). */
  replace?: boolean;
  /** Curriculum only: POST answered 409 because the course already has one. */
  conflict?: boolean;
}

/** A dropped material waiting in the review list for its topic tag (#167). */
interface PendingFile {
  id: string;
  file: File;
  /** Curriculum topic id ('' = auto-detect). */
  topicId: string;
}

const POLL_INTERVAL_MS = 2_000;
const MAX_POLL_BACKOFF_MS = 30_000;
/** Consecutive failed status checks before we stop and offer a retry. */
const MAX_POLL_ERRORS = 6;
const PROCESSING_TIMEOUT_MS = 15 * 60_000;
const SLOW_QUEUE_MS = 2 * 60_000;
const MAX_UPLOAD_MB = Math.round(MAX_UPLOAD_BYTES / (1024 * 1024));

// The backend sends a human-readable `message` with each stage; the switch is
// only a fallback for workers that predate it.
function progressLabel(p: IngestTaskProgress): string {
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

function formatMb(bytes: number) {
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function rejectReason(file: File): string | null {
  const isPdfName = file.name.toLowerCase().endsWith('.pdf');
  const isPdfType = !file.type || file.type === 'application/pdf' || file.type === 'application/x-pdf';
  if (!isPdfName || !isPdfType) return 'not a PDF';
  if (file.size === 0) return 'file is empty';
  if (file.size > MAX_UPLOAD_BYTES) return `${formatMb(file.size)}, limit is ${MAX_UPLOAD_MB} MB`;
  return null;
}

function newId() {
  return typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

/** Wall-clock time; only called from event handlers and timers. */
const now = () => Date.now();

const isActive = (f: UploadFile) => f.status === 'uploading' || f.status === 'processing';

export default function UploadMaterials({ params }: { params: Promise<{ code: string }> }) {
  const { code: courseCode } = use(params);
  const [items, setItems] = useState<UploadFile[]>([]);
  const [deletingFilename, setDeletingFilename] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<{ name: string; kind: UploadKind } | null>(null);
  const [activeTab, setActiveTab] = useState<Tab>('materials');
  const [selectedTopic, setSelectedTopic] = useState('');
  // Document whose stored topic analysis is shown (null = the most recent one).
  const [shownAnalysisName, setShownAnalysisName] = useState<string | null>(null);
  // Several materials dropped at once wait here so each can get its own topic before upload.
  const [pending, setPending] = useState<PendingFile[]>([]);
  // A course holds one curriculum; a second upload asks before replacing it.
  const [pendingReplace, setPendingReplace] = useState<UploadFile | null>(null);

  // Authoritative, synchronously readable copy of `items` (handlers and timers read it).
  const itemsRef = useRef<UploadFile[]>([]);
  const batchRef = useRef(0);
  const [currentBatch, setCurrentBatch] = useState(0);
  const timers = useRef(new Map<string, ReturnType<typeof setTimeout>>());
  const pollMeta = useRef(new Map<string, { errors: number; startedAt: number }>());
  const mounted = useRef(true);

  const queryClient = useQueryClient();
  const { showToast } = useToast();

  useEffect(() => {
    mounted.current = true;
    const pending = timers.current;
    return () => {
      mounted.current = false;
      pending.forEach(clearTimeout);
      pending.clear();
    };
  }, []);

  const { data: course, isError: courseError, error: courseErr, refetch: refetchCourse } = useQuery({
    queryKey: ['course', courseCode],
    queryFn: () => coursesApi.get(courseCode),
    staleTime: 30_000,
    retry: (count, err) => {
      const status = axios.isAxiosError(err) ? err.response?.status : undefined;
      return status !== 404 && status !== 403 && count < 2;
    },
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
    queryFn: () => ingestionApi.getCurriculumDraft(courseCode).catch((err: unknown) => {
      if (axios.isAxiosError(err) && err.response?.status === 404) return null;
      throw err;
    }),
    staleTime: 10_000,
  });

  const { data: stats, isLoading: statsLoading, isError: statsError, refetch: refetchStats } = useQuery({
    queryKey: ['stats', courseCode],
    queryFn: () => coursesApi.getStats(courseCode),
    staleTime: 30_000,
  });

  // Approved curriculum topics grouped by module; values are topic ids (#166).
  const topicOptions = curriculumTopicOptions(curriculum);
  const pickedTopic = topicOptions.find(o => o.value === selectedTopic);
  const topicValue = pickedTopic ? selectedTopic : '';

  const commit = (fn: (prev: UploadFile[]) => UploadFile[]) => {
    itemsRef.current = fn(itemsRef.current);
    setItems(itemsRef.current);
  };
  const patch = (id: string, p: Partial<UploadFile>) =>
    commit(prev => prev.map(f => (f.id === id ? { ...f, ...p } : f)));

  const announceBatch = () => {
    const batchItems = itemsRef.current.filter(f => f.batch === batchRef.current);
    if (batchItems.length === 0 || batchItems.some(isActive)) return;
    const done = batchItems.filter(f => f.status === 'done');
    // A 409 conflict opens the replace dialog; no failure toast on top of it.
    const failed = batchItems.filter(f => f.status === 'error' && !f.conflict);
    const duplicates = done.filter(f => f.duplicate);
    const processed = done.length - duplicates.length;

    if (failed.length === 0) {
      if (processed > 0 && done.some(f => f.kind === 'curriculum' && !f.duplicate)) {
        showToast('Curriculum extracted: review the draft before it goes live', 'success');
      } else if (processed > 0) {
        showToast(
          processed === 1 && done.length === 1
            ? `"${done[0].name}" uploaded and processed`
            : `${processed} file${processed === 1 ? '' : 's'} uploaded and processed`,
          'success',
        );
      }
    } else if (failed.length === 1 && batchItems.length === 1) {
      showToast(`"${failed[0].name}" failed: ${failed[0].error}`, 'error');
    } else {
      showToast(`${failed.length} of ${batchItems.length} files failed. See the upload list for details.`, 'error');
    }
    if (duplicates.length > 0) {
      showToast(
        duplicates.length === 1
          ? `"${duplicates[0].name}" was already uploaded, so it was skipped`
          : `${duplicates.length} files were already uploaded, so they were skipped`,
        'info',
      );
    }
    // Finished files now show in the document list; keep only failures (for retry/dismiss).
    commit(prev => prev.filter(f => f.status !== 'done'));
  };

  const settle = (id: string, p: Partial<UploadFile>) => {
    timers.current.delete(id);
    pollMeta.current.delete(id);
    patch(id, p);
    announceBatch();
  };

  const schedulePoll = (id: string, taskId: string, delay: number) => {
    if (!mounted.current) return;
    const t = setTimeout(() => {
      timers.current.delete(id);
      void pollOnce(id, taskId);
    }, delay);
    timers.current.set(id, t);
  };

  async function pollOnce(id: string, taskId: string) {
    if (!mounted.current) return;
    const meta = pollMeta.current.get(id) ?? { errors: 0, startedAt: now() };
    pollMeta.current.set(id, meta);

    let result;
    try {
      result = await ingestionApi.pollTask(taskId);
    } catch (err) {
      if (!mounted.current) return;
      if (axios.isAxiosError(err) && err.response?.status === 404) {
        settle(id, { status: 'error', pollLost: false, error: 'Processing task not found. Retry to upload the file again.' });
        return;
      }
      meta.errors += 1;
      if (meta.errors >= MAX_POLL_ERRORS) {
        settle(id, {
          status: 'error',
          pollLost: true,
          error: `Couldn't check processing status (${getErrorMessage(err)}). The file may still be processing; retry to check again.`,
        });
        return;
      }
      patch(id, { stage: 'Connection problem, retrying…' });
      schedulePoll(id, taskId, Math.min(POLL_INTERVAL_MS * 2 ** meta.errors, MAX_POLL_BACKOFF_MS));
      return;
    }
    if (!mounted.current) return;
    meta.errors = 0;

    if (result.status === 'SUCCESS') {
      const item = itemsRef.current.find(f => f.id === id);
      const res = result.result ?? {};
      // The analysis is stored with the document; show the new file's once the list refetches.
      if (item?.kind === 'material' && res.topic_analysis && typeof res.document_title === 'string') {
        setShownAnalysisName(res.document_title);
      }
      queryClient.invalidateQueries({ queryKey: ['stats', courseCode] });
      queryClient.invalidateQueries({ queryKey: ['topics', courseCode] });
      queryClient.invalidateQueries({ queryKey: ['course', courseCode] });
      if (item?.kind === 'curriculum') {
        queryClient.invalidateQueries({ queryKey: ['curriculum', courseCode] });
        queryClient.invalidateQueries({ queryKey: ['curriculumDraft', courseCode] });
      }
      settle(id, { status: 'done', progress: 100, stage: 'Done', duplicate: res.status === 'already_ingested' });
      return;
    }
    if (result.status === 'FAILURE' || result.status === 'REVOKED' || result.status === 'EXPIRED') {
      settle(id, {
        status: 'error',
        pollLost: false,
        error: result.error || (result.status === 'REVOKED' ? 'Processing was cancelled.' : 'Processing failed on the server.'),
      });
      return;
    }

    const elapsed = now() - meta.startedAt;
    if (elapsed > PROCESSING_TIMEOUT_MS) {
      settle(id, {
        status: 'error',
        pollLost: true,
        error: 'Still not finished after 15 minutes. The background worker may be offline; check back later or retry.',
      });
      return;
    }
    if (result.progress) {
      patch(id, { progress: result.progress.percent ?? 0, stage: progressLabel(result.progress) });
    } else if (result.status === 'PENDING' && elapsed > SLOW_QUEUE_MS) {
      patch(id, { stage: 'Still queued. The background worker may be busy or offline.' });
    }
    schedulePoll(id, taskId, POLL_INTERVAL_MS);
  }

  const nextBatch = () => {
    if (!itemsRef.current.some(isActive)) {
      batchRef.current += 1;
      setCurrentBatch(batchRef.current);
    }
    return batchRef.current;
  };

  const startUpload = (item: UploadFile) => {
    const { id, file, kind, topic, topicId } = item;
    const call = kind === 'material'
      ? (f: File, code: string, t: string, onProgress: (pct: number) => void) =>
          ingestionApi.ingestPdf(f, code, t, onProgress, topicId)
      : item.replace ? ingestionApi.replaceCurriculum : ingestionApi.uploadCurriculum;
    call(file, courseCode, topic, pct => {
      if (mounted.current) patch(id, { progress: pct });
    })
      .then(data => {
        if (!mounted.current) return;
        patch(id, { status: 'processing', progress: 0, stage: 'Queued…', taskId: data.task_id });
        pollMeta.current.set(id, { errors: 0, startedAt: now() });
        schedulePoll(id, data.task_id, POLL_INTERVAL_MS);
      })
      .catch(err => {
        if (!mounted.current) return;
        if (kind === 'curriculum' && !item.replace && axios.isAxiosError(err) && err.response?.status === 409) {
          // POST answers 409 when the course already has a curriculum: ask before replacing.
          const conflicted: UploadFile = { ...item, status: 'error', conflict: true, error: 'This course already has a curriculum.' };
          setPendingReplace(conflicted);
          settle(id, conflicted);
          return;
        }
        settle(id, { status: 'error', pollLost: false, error: getErrorMessage(err, 'Upload failed.') });
      });
  };

  const handleFiles = (files: File[], kind: UploadKind) => {
    const accepted: File[] = [];
    const rejected: string[] = [];
    for (const f of files) {
      const reason = rejectReason(f);
      if (reason) rejected.push(`${f.name} (${reason})`);
      else accepted.push(f);
    }
    if (rejected.length > 0) {
      showToast(
        `Skipped ${rejected.length === 1 ? rejected[0] : `${rejected.length} files: ${rejected.join(', ')}`}. Only PDF files up to ${MAX_UPLOAD_MB} MB can be uploaded.`,
        'error',
      );
    }
    if (accepted.length === 0) return;
    // One curriculum per course: only the first file is used.
    if (kind === 'curriculum' && accepted.length > 1) {
      showToast(`A course has one curriculum, so only "${accepted[0].name}" was uploaded.`, 'info');
      accepted.splice(1);
    }

    // Several materials (or more added to an open review list): let faculty tag each file first.
    // A single drop keeps the fast path and uploads straight away with the default topic.
    if (kind === 'material' && topicOptions.length > 0 && (accepted.length > 1 || pending.length > 0)) {
      setPending(prev => [...prev, ...accepted.map(file => ({ id: newId(), file, topicId: topicValue }))]);
      return;
    }
    const tag = kind === 'material' ? pickedTopic : undefined;
    queueUploads(accepted.map(file => ({ file, kind, topicId: tag?.value ?? '' })));
  };

  const queueUploads = (files: { file: File; kind: UploadKind; topicId: string }[]) => {
    if (files.length === 0) return;
    const batch = nextBatch();
    const entries: UploadFile[] = files.map(({ file, kind, topicId }) => {
      const tag = topicId ? topicOptions.find(o => o.value === topicId) : undefined;
      return {
        id: newId(),
        name: file.name,
        size: formatMb(file.size),
        kind,
        topic: tag?.label ?? '',
        topicId: tag?.value,
        file,
        batch,
        status: 'uploading',
        progress: 0,
      };
    });
    commit(prev => [...prev, ...entries]);
    entries.forEach(startUpload);
  };

  const setPendingTopic = (id: string, topicId: string) =>
    setPending(prev => prev.map(p => (p.id === id ? { ...p, topicId } : p)));

  const uploadPending = () => {
    const files = pending.map(p => ({ file: p.file, kind: 'material' as const, topicId: p.topicId }));
    setPending([]);
    queueUploads(files);
  };

  const retryItem = (item: UploadFile) => {
    if (item.conflict) {
      setPendingReplace(item);
      return;
    }
    const batch = nextBatch();
    if (item.pollLost && item.taskId) {
      patch(item.id, { status: 'processing', error: undefined, pollLost: false, stage: 'Checking status…', batch });
      pollMeta.current.set(item.id, { errors: 0, startedAt: now() });
      schedulePoll(item.id, item.taskId, 0);
    } else {
      const reset: UploadFile = { ...item, status: 'uploading', progress: 0, error: undefined, stage: undefined, taskId: undefined, batch };
      patch(item.id, reset);
      startUpload(reset);
    }
  };

  const dismissItem = (id: string) => commit(prev => prev.filter(f => f.id !== id));

  const confirmReplace = () => {
    if (!pendingReplace) return;
    const item = pendingReplace;
    setPendingReplace(null);
    const batch = nextBatch();
    const reset: UploadFile = {
      ...item, status: 'uploading', progress: 0, error: undefined, stage: undefined, taskId: undefined,
      conflict: false, replace: true, batch,
    };
    if (itemsRef.current.some(f => f.id === item.id)) patch(item.id, reset);
    else commit(prev => [...prev, reset]);
    startUpload(reset);
  };

  const handleDeleteDoc = useCallback(async () => {
    if (!pendingDelete) return;
    const { name, kind } = pendingDelete;
    setPendingDelete(null);
    setDeletingFilename(name);
    try {
      if (kind === 'material') {
        await ingestionApi.deleteMaterial(courseCode, name);
      } else {
        await ingestionApi.deleteCurriculum(courseCode, name);
      }
      queryClient.invalidateQueries({ queryKey: ['stats', courseCode] });
      queryClient.invalidateQueries({ queryKey: ['topics', courseCode] });
      queryClient.invalidateQueries({ queryKey: ['curriculum', courseCode] });
      queryClient.invalidateQueries({ queryKey: ['curriculumDraft', courseCode] });
      showToast('Document deleted', 'success');
    } catch (err) {
      showToast(getErrorMessage(err, 'Failed to delete document'), 'error');
    } finally {
      setDeletingFilename(null);
    }
  }, [pendingDelete, courseCode, queryClient, showToast]);

  const tabs = [
    { key: 'materials', label: 'Materials' },
    { key: 'curriculum', label: 'Curriculum' },
    { key: 'guardrails', label: 'Guardrail log' },
  ];

  const statusColor: Record<UploadStatus, string> = {
    uploading: 'primary', processing: 'primary', done: 'secondary', error: 'error',
  };

  const batchItems = items.filter(f => f.batch === currentBatch);
  const batchActive = batchItems.some(isActive);
  const batchFinished = batchItems.filter(f => !isActive(f)).length;
  const batchFailed = batchItems.filter(f => f.status === 'error').length;
  const batchPercent = batchItems.length > 0
    ? Math.min(100, Math.round(batchItems.reduce((sum, f) => sum + (isActive(f) ? f.progress || 0 : 100), 0) / batchItems.length))
    : 0;

  // Stored per document by the server, oldest first; default to the latest upload.
  const analyzedDocs = (stats?.documents ?? []).filter(d => d.topic_analysis?.topics);
  const shownAnalysis = analyzedDocs.find(d => d.name === shownAnalysisName) ?? analyzedDocs[analyzedDocs.length - 1];
  const topicAnalysis = shownAnalysis?.topic_analysis;

  const courseStatus = axios.isAxiosError(courseErr) ? courseErr.response?.status : undefined;
  if (courseError && (courseStatus === 404 || courseStatus === 403)) {
    return (
      <AppShell navRole="faculty" activeNavKey="courses">
        <div className={styles.container}>
          <header className={styles.header}>
            <h1 className={styles.pageTitle}>Course not found</h1>
            <p className={styles.pageSubtitle}>
              {courseStatus === 404
                ? `There is no course with the code ${courseCode}.`
                : `You don't have access to ${courseCode}.`}
            </p>
          </header>
          <Link href="/faculty/dashboard" className={styles.linkBtn}>Back to dashboard</Link>
        </div>
      </AppShell>
    );
  }

  const courseLabel = course?.course_name ? `${courseCode} (${course.course_name})` : courseCode;

  const renderDocRow = (
    doc: { name: string; topic?: string; flagged?: boolean; flag_reasons?: DocumentFlagReason[] },
    i: number,
    kind: UploadKind,
  ) => (
    <div key={`${doc.name}-${i}`} className={styles.docItem}>
      <div className={styles.docIcon}>
        <FileText size={20} />
      </div>
      <div className={styles.docInfo}>
        <span className={styles.docName} title={doc.name}>{doc.name}</span>
        {kind === 'material' && doc.topic && (
          <span className={styles.docTopic} title={doc.topic}>Topic: {doc.topic}</span>
        )}
        {doc.flagged && (
          <div className={styles.flagWarning}>
            <ShieldAlert size={16} />
            {kind === 'material' ? (
              <span>
                Contains instruction-like text
                {doc.flag_reasons?.[0]?.page ? ` (e.g. page ${doc.flag_reasons[0].page})` : ''}.
                It is still used, but the tutor treats it as data only. Review the file.
              </span>
            ) : (
              <span>Contains instruction-like text. Still used as data only; review the file.</span>
            )}
          </div>
        )}
      </div>
      <button
        type="button"
        className={styles.deleteBtn}
        onClick={() => setPendingDelete({ name: doc.name, kind })}
        disabled={deletingFilename === doc.name}
        aria-label={`Delete ${doc.name}`}
        title={`Delete ${doc.name}`}
      >
        <Trash2 size={16} />
      </button>
    </div>
  );

  return (
    <AppShell
      navRole="faculty"
      activeNavKey="courses"
      topBarVariant="tabs"
      tabs={tabs}
      activeTab={activeTab}
      onTabChange={(tab: string) => setActiveTab(tab as Tab)}
    >
      <div className={styles.container}>
        <header className={styles.header}>
          <h1 className={styles.pageTitle}>
            {activeTab === 'materials' ? 'Upload Materials' : activeTab === 'curriculum' ? 'Upload Curriculum' : 'Guardrail Log'}
          </h1>
          <p className={styles.pageSubtitle}>
            {activeTab === 'materials'
              ? `Upload PDF reading materials for ${courseLabel}. Files are automatically processed and indexed for the AI knowledge base.`
              : activeTab === 'curriculum'
                ? `Upload the curriculum/syllabus PDF for ${courseLabel}. Topics will be extracted and used for scope detection and analytics.`
                : `Questions the AI tutor refused or answered beyond the course materials in ${courseLabel}.`}
            {activeTab !== 'guardrails' && ` PDF only, up to ${MAX_UPLOAD_MB} MB per file.`}
          </p>
          {course && <CourseHeaderActions course={course} />}
        </header>

        {activeTab === 'guardrails' ? (
          <GuardrailLogPanel courseCode={courseCode} />
        ) : (
        <div className={styles.layout}>
          <div className={styles.leftPanel}>
            {activeTab === 'materials' && (
              topicOptions.length > 0 ? (
                <div className={styles.topicFilter}>
                  <Combobox
                    id="upload-topic"
                    label="Topic for new uploads"
                    labelClassName={styles.topicLabel}
                    value={topicValue}
                    onChange={setSelectedTopic}
                    options={topicOptions}
                    anyOptionLabel="Auto-detect (recommended)"
                    placeholder="Auto-detect (recommended)"
                    noMatchMessage="No topic or module matches."
                    hint="Drop several files to review and change the topic of each one before it uploads."
                  />
                </div>
              ) : (
                <div className={styles.topicHint}>
                  Topics are detected automatically. To tag materials by topic, first{' '}
                  <button type="button" className={styles.inlineLink} onClick={() => setActiveTab('curriculum')}>
                    upload and approve a curriculum
                  </button>.
                </div>
              )
            )}
            <Dropzone
              accept=".pdf,application/pdf"
              maxSizeMB={MAX_UPLOAD_MB}
              multiple={activeTab === 'materials'}
              onDrop={(files: File[]) => handleFiles(files, activeTab === 'materials' ? 'material' : 'curriculum')}
            />

            {activeTab === 'materials' && pending.length > 0 && (
              <section className={styles.reviewQueue} aria-labelledby="review-title">
                <h3 id="review-title" className={styles.sectionTitle}>Review before upload ({pending.length})</h3>
                {pending.map(p => (
                  <div key={p.id} className={styles.queueItem}>
                    <FileText size={24} className={styles.queueIcon} />
                    <div className={styles.queueBody}>
                      <div className={styles.queueRow}>
                        <span className={styles.queueItemName} title={p.file.name}>{p.file.name}</span>
                        <span className={styles.queueItemSize}>{formatMb(p.file.size)}</span>
                      </div>
                      <Combobox
                        id={`review-topic-${p.id}`}
                        label={`Topic for ${p.file.name}`}
                        labelClassName={styles.srOnly}
                        value={p.topicId}
                        onChange={v => setPendingTopic(p.id, v)}
                        options={topicOptions}
                        anyOptionLabel="Auto-detect (recommended)"
                        placeholder="Auto-detect (recommended)"
                        noMatchMessage="No topic or module matches."
                      />
                    </div>
                    <button
                      type="button"
                      className={styles.iconBtn}
                      onClick={() => setPending(prev => prev.filter(x => x.id !== p.id))}
                      aria-label={`Remove ${p.file.name}`}
                      title="Remove"
                    >
                      <X size={16} />
                    </button>
                  </div>
                ))}
                <div className={styles.reviewActions}>
                  <button type="button" className={styles.modalCancel} onClick={() => setPending([])}>Cancel</button>
                  <button type="button" className={styles.primaryBtn} onClick={uploadPending}>
                    Upload {pending.length} file{pending.length === 1 ? '' : 's'}
                  </button>
                </div>
              </section>
            )}

            {items.length > 0 && (
              <div className={styles.uploadQueue} aria-live="polite">
                {batchActive && batchItems.length > 1 && (
                  <div className={styles.batchSummary}>
                    <span className={styles.batchLabel}>
                      {batchFinished}/{batchItems.length} finished · {batchPercent}%
                      {batchFailed > 0 ? ` (${batchFailed} failed)` : ''}
                    </span>
                    <div className={styles.queueProgress}>
                      <div className={styles.queueProgressFill} style={{ width: `${batchPercent}%` }} />
                    </div>
                  </div>
                )}
                <h3 className={styles.sectionTitle}>Upload Queue ({items.length})</h3>
                {items.map(f => (
                  <div key={f.id} className={styles.queueItem}>
                    <FileText size={24} className={styles.queueIcon} />
                    <div className={styles.queueBody}>
                      <div className={styles.queueRow}>
                        <span className={styles.queueItemName} title={f.name}>{f.name}</span>
                        <span className={styles.queueItemSize}>{f.size}</span>
                      </div>
                      <span className={styles.queueItemMeta} title={f.topic || undefined}>
                        {f.kind === 'curriculum' ? 'Curriculum' : f.topic ? `Topic: ${f.topic}` : 'Topic: auto-detect'}
                      </span>
                      {f.status !== 'error' && (
                        <div className={styles.queueProgress}>
                          <div className={styles.queueProgressFill} style={{ width: `${f.progress}%` }} />
                        </div>
                      )}
                      {f.status === 'error' ? (
                        <span className={styles.queueError} role="alert">{f.error || 'Upload failed.'}</span>
                      ) : (
                        <span className={styles.queueItemMeta}>
                          {f.status === 'uploading' ? 'Uploading…' : f.stage}
                        </span>
                      )}
                    </div>
                    {f.status === 'error' ? (
                      <div className={styles.queueActions}>
                        <button type="button" className={styles.iconBtn} onClick={() => retryItem(f)} aria-label={`Retry ${f.name}`} title="Retry">
                          <RotateCcw size={16} />
                        </button>
                        <button type="button" className={styles.iconBtn} onClick={() => dismissItem(f.id)} aria-label={`Dismiss ${f.name}`} title="Dismiss">
                          <X size={16} />
                        </button>
                      </div>
                    ) : (
                      <Badge variant={f.status === 'done' ? 'solid' : 'pulse'} color={statusColor[f.status]}>
                        {f.status === 'done' ? 'Done' : `${f.progress}%`}
                      </Badge>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className={styles.rightPanel}>
            <h3 className={styles.sectionTitle}>
              {activeTab === 'materials' ? 'Course Materials' : 'Curriculum Files'}
            </h3>
            {statsLoading && (
              <div className={styles.loadingContainer}>
                <div className={styles.spinner} />
              </div>
            )}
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

            {activeTab === 'materials' && !statsLoading && (
              <>
                <div className={styles.docList}>
                  {stats?.documents?.length > 0 ? (
                    stats.documents.map((doc, i) => renderDocRow(doc, i, 'material'))
                  ) : (
                    <div className={styles.emptyDocs}>
                      <p className={styles.emptyText}>No materials uploaded yet.</p>
                    </div>
                  )}
                </div>
                {topicAnalysis && shownAnalysis && (
                  <div style={{ marginTop: 'var(--space-6)' }}>
                    <div className={styles.analysisHeader}>
                      <h3 className={styles.sectionTitle} style={{ marginBottom: 0, minWidth: 0 }}>
                        Topic Analysis
                      </h3>
                    </div>
                    {analyzedDocs.length > 1 ? (
                      <div className={styles.topicFilter}>
                        <label htmlFor="analysis-file" className={styles.topicLabel}>File</label>
                        <select
                          id="analysis-file"
                          className={styles.topicSelect}
                          value={shownAnalysis.name}
                          title={shownAnalysis.name}
                          onChange={e => setShownAnalysisName(e.target.value)}
                        >
                          {analyzedDocs.map(d => (
                            <option key={d.name} value={d.name}>{d.name}</option>
                          ))}
                        </select>
                      </div>
                    ) : (
                      <p className={styles.analysisFile} title={shownAnalysis.name}>
                        For {shownAnalysis.name}
                      </p>
                    )}
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
                      {topicAnalysis.topics.map((t, i) => (
                        <div key={i} className={styles.topicCard}>
                          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 'var(--space-2)', marginBottom: 4 }}>
                            <span className={styles.topicName}>{t.topic_name}</span>
                            <span style={{ font: 'var(--text-body-sm)', color: 'var(--color-on-surface-variant)', flexShrink: 0 }}>{t.coverage_pct}%</span>
                          </div>
                          <div style={{ height: 8, background: 'var(--color-surface-container-high)', borderRadius: 4, overflow: 'hidden', marginBottom: 4 }}>
                            <div style={{ height: '100%', width: `${Math.min(t.coverage_pct, 100)}%`, background: 'var(--color-primary)', borderRadius: 4, transition: 'width 0.3s' }} />
                          </div>
                          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 'var(--space-3)', font: 'var(--text-body-sm)', color: 'var(--color-on-surface-variant)' }}>
                            {t.page_min != null && <span>p.{t.page_min}-{t.page_max}</span>}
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
                          <div key={i} style={{ display: 'flex', justifyContent: 'space-between', gap: 'var(--space-3)', font: 'var(--text-body-sm)', padding: 'var(--space-1) 0' }}>
                            <span style={{ minWidth: 0, overflowWrap: 'anywhere' }}>{m.module}</span>
                            <span style={{ flexShrink: 0 }}>{m.topics_covered}/{m.topics_total} topics ({m.coverage_pct}%)</span>
                          </div>
                        ))}
                      </div>
                    )}
                    {topicAnalysis.extra_topics?.length > 0 && (
                      <div style={{ marginTop: 'var(--space-4)' }}>
                        <h4 style={{ font: 'var(--text-label-md)', marginBottom: 'var(--space-2)' }}>Extra Topics Found</h4>
                        {topicAnalysis.extra_topics.map((e, i) => (
                          <div key={i} style={{ font: 'var(--text-body-sm)', padding: 'var(--space-1) 0' }}>
                            {e.name}{e.page_range?.length >= 2 ? ` (p.${e.page_range[0]}-${e.page_range[1]})` : ''}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </>
            )}

            {activeTab === 'curriculum' && !statsLoading && (
              <>
                <div className={styles.docList} style={{ flex: 'none' }}>
                  {stats?.curriculum_docs?.length > 0 ? (
                    stats.curriculum_docs.map((doc, i) => renderDocRow(doc, i, 'curriculum'))
                  ) : (
                    <p className={styles.emptyText} style={{ padding: 'var(--space-4) 0' }}>
                      No curriculum uploaded yet.
                    </p>
                  )}
                </div>
                {draft && (
                  <div className={styles.topicCard} style={{ marginTop: 'var(--space-4)', borderColor: 'var(--color-primary)' }}>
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
                    <p className={styles.emptyText} style={{ padding: 'var(--space-4)' }}>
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
            <button type="button" className={styles.modalCancel} onClick={() => setPendingReplace(null)}>Cancel</button>
            <button type="button" className={styles.modalConfirm} onClick={confirmReplace}>Replace</button>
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
            <button type="button" className={styles.modalCancel} onClick={() => setPendingDelete(null)}>Cancel</button>
            <button type="button" className={styles.modalConfirm} onClick={handleDeleteDoc}>Delete</button>
          </>
        }
      >
        <p className={styles.modalText}>
          Delete &ldquo;{pendingDelete?.name}&rdquo;? This will remove all related chunks and embeddings.
        </p>
      </Modal>
    </AppShell>
  );
}
