"use client";

import React, { useState, useCallback, useEffect, useRef, use } from 'react';
import { useSearchParams } from 'next/navigation';
import axios from 'axios';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { RotateCcw, Trash2, X } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import Dropzone from '@/app/components/Dropzone';
import Modal from '@/app/components/Modal';
import CurriculumView from '@/app/components/CurriculumView';
import { useToast } from '@/app/components/ToastContext';
import { Button, ButtonLink, Empty, Loading, Mark, Notice, PageHead, Stroke, Tabs, Tag } from '@/app/components/ui';
import { ingestionApi, MAX_UPLOAD_BYTES, type IngestTaskProgress } from '@/lib/api/ingestion';
import { coursesApi } from '@/lib/api/courses';
import type { DocumentFlagReason } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { setUrlParams, topicsQuery, useCourses } from '@/lib/queries';
import GuardrailLogPanel from './GuardrailLogPanel';
import styles from './UploadMaterials.module.css';

type UploadKind = 'material' | 'curriculum';
type UploadStatus = 'uploading' | 'processing' | 'done' | 'error';
const TABS = [
  { key: 'materials', label: 'Notes' },
  { key: 'curriculum', label: 'Syllabus' },
  { key: 'guardrails', label: 'Held-back questions' },
] as const;
type Tab = (typeof TABS)[number]['key'];

interface UploadFile {
  id: string;
  name: string;
  size: string;
  kind: UploadKind;
  /** Topic tag sent with the upload ('' = auto-detect). Snapshot taken at drop time. */
  topic: string;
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

interface TopicAnalysis {
  topics: { topic_name: string; chunk_count: number; coverage_pct: number; page_min: number; page_max: number; depth: string }[];
  module_coverage: { module: string; topics_total: number; topics_covered: number; coverage_pct: number }[];
  extra_topics: { name: string; page_range: number[]; description: string }[];
  total_chunks: number;
  uncategorized_chunks: number;
}

interface FileAnalysis {
  key: string;
  fileName: string;
  analysis: TopicAnalysis;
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

function analysisStorageKey(courseCode: string) {
  return `topic-analysis:${courseCode}`;
}

function loadAnalyses(courseCode: string): FileAnalysis[] {
  if (typeof window === 'undefined') return [];
  try {
    const raw = window.sessionStorage.getItem(analysisStorageKey(courseCode));
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

/** Wall-clock time; only called from event handlers and timers. */
const now = () => Date.now();

const isActive = (f: UploadFile) => f.status === 'uploading' || f.status === 'processing';

export default function UploadMaterials({ params }: { params: Promise<{ code: string }> }) {
  const { code: courseCode } = use(params);
  const [items, setItems] = useState<UploadFile[]>([]);
  const [deletingFilename, setDeletingFilename] = useState<string | null>(null);
  const [pendingDelete, setPendingDelete] = useState<{ name: string; kind: UploadKind } | null>(null);
  const tabParam = useSearchParams().get('tab');
  const [activeTab, setTab] = useState<Tab>(() => TABS.find(t => t.key === tabParam)?.key ?? 'materials');
  const setActiveTab = (tab: Tab) => {
    setTab(tab);
    setUrlParams({ tab: tab === 'materials' ? null : tab });
  };
  const [selectedTopic, setSelectedTopic] = useState('');
  // RoleGate renders this page only after client hydration, so reading sessionStorage here is safe.
  const [analyses, setAnalyses] = useState<FileAnalysis[]>(() => loadAnalyses(courseCode));
  const [shownAnalysisKey, setShownAnalysisKey] = useState<string | null>(null);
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

  // Only the course list counts students.
  const { data: allCourses = [] } = useCourses();

  // A closed tab aborts a file that is still being sent (processing carries on server-side).
  const uploading = items.some(f => f.status === 'uploading');
  useEffect(() => {
    if (!uploading) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [uploading]);

  const { data: topics = [], isError: topicsError, refetch: refetchTopics } = useQuery(topicsQuery(courseCode));

  const { data: curriculum, isLoading: curriculumLoading, isError: curriculumError, refetch: refetchCurriculum } = useQuery({
    queryKey: ['curriculum', courseCode],
    queryFn: () => coursesApi.getCurriculum(courseCode),
    staleTime: 30_000,
  });

  const { data: draft, isError: draftError, refetch: refetchDraft } = useQuery({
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

  // Topic names are what the backend stores on chunks, so they double as option values; drop duplicates.
  const topicOptions: string[] = Array.from(
    new Set<string>(topics.map((t: { topic_name?: string }) => t.topic_name).filter(Boolean)),
  );
  const topicValue = topicOptions.includes(selectedTopic) ? selectedTopic : '';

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
        showToast('Syllabus read. Review the draft before students see it', 'success');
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

  const recordAnalysis = (fileName: string, analysis: TopicAnalysis) => {
    const key = newId();
    setAnalyses(prev => {
      const next = [...prev.filter(a => a.fileName !== fileName), { key, fileName, analysis }];
      try {
        window.sessionStorage.setItem(analysisStorageKey(courseCode), JSON.stringify(next));
      } catch {
        // Storage full or disabled: results still show for this page view.
      }
      return next;
    });
    setShownAnalysisKey(key);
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
      if (item && res.topic_analysis) recordAnalysis(item.name, res.topic_analysis as TopicAnalysis);
      queryClient.invalidateQueries({ queryKey: ['stats', courseCode] });
      queryClient.invalidateQueries({ queryKey: ['topics', courseCode] });
      queryClient.invalidateQueries({ queryKey: ['course', courseCode] });
      queryClient.invalidateQueries({ queryKey: ['courses'] });
      queryClient.invalidateQueries({ queryKey: ['analytics', courseCode] });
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
    const { id, file, kind, topic } = item;
    const call = kind === 'material'
      ? ingestionApi.ingestPdf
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
          const conflicted: UploadFile = { ...item, status: 'error', conflict: true, error: 'This course already has a syllabus.' };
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
      showToast(`A course has one syllabus, so only "${accepted[0].name}" was uploaded.`, 'info');
      accepted.splice(1);
    }

    const batch = nextBatch();
    const topic = kind === 'material' ? topicValue : '';
    const entries: UploadFile[] = accepted.map(file => ({
      id: newId(),
      name: file.name,
      size: formatMb(file.size),
      kind,
      topic,
      file,
      batch,
      status: 'uploading',
      progress: 0,
    }));
    commit(prev => [...prev, ...entries]);
    entries.forEach(startUpload);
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

  const dropAnalyses = useCallback((matches: (a: FileAnalysis) => boolean) => {
    setAnalyses(prev => {
      const next = prev.filter(a => !matches(a));
      try {
        window.sessionStorage.setItem(analysisStorageKey(courseCode), JSON.stringify(next));
      } catch {
        // ignore
      }
      return next;
    });
  }, [courseCode]);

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
      queryClient.invalidateQueries({ queryKey: ['course', courseCode] });
      queryClient.invalidateQueries({ queryKey: ['courses'] });
      queryClient.invalidateQueries({ queryKey: ['analytics', courseCode] });
      if (kind === 'material') dropAnalyses(a => a.fileName === name);
      showToast('Document deleted', 'success');
    } catch (err) {
      showToast(getErrorMessage(err, 'Couldn’t delete that document'), 'error');
    } finally {
      setDeletingFilename(null);
    }
  }, [pendingDelete, courseCode, queryClient, showToast, dropAnalyses]);

  const removeAnalysis = (key: string) => {
    dropAnalyses(a => a.key === key);
    setShownAnalysisKey(null);
  };

  const batchItems = items.filter(f => f.batch === currentBatch);
  const batchActive = batchItems.some(isActive);
  const batchFinished = batchItems.filter(f => !isActive(f)).length;
  const batchFailed = batchItems.filter(f => f.status === 'error').length;
  const batchPercent = batchItems.length > 0
    ? Math.min(100, Math.round(batchItems.reduce((sum, f) => sum + (isActive(f) ? f.progress || 0 : 100), 0) / batchItems.length))
    : 0;

  const shownAnalysis = analyses.find(a => a.key === shownAnalysisKey) ?? analyses[analyses.length - 1];
  const topicAnalysis = shownAnalysis?.analysis;

  const courseStatus = axios.isAxiosError(courseErr) ? courseErr.response?.status : undefined;
  if (courseError && (courseStatus === 404 || courseStatus === 403)) {
    return (
      <AppShell role="faculty" nav="home" back={{ href: '/faculty/dashboard', label: 'Your courses' }}>
        <PageHead title={courseStatus === 404 ? 'Course not found' : 'No access to this course'}>
          {courseStatus === 404 ? `There’s no course with the code ${courseCode}.` : `${courseCode} belongs to someone else.`}
        </PageHead>
      </AppShell>
    );
  }

  const students = allCourses.find(c => c.course_code === courseCode)?.student_count;
  const kind: UploadKind = activeTab === 'curriculum' ? 'curriculum' : 'material';
  const queue = items.filter(f => f.kind === kind);

  const renderDocRow = (
    doc: { name: string; flagged?: boolean; flag_reasons?: DocumentFlagReason[] },
    i: number,
    docKind: UploadKind,
  ) => (
    <li key={`${doc.name}-${i}`}>
      <div className={styles.docText}>
        <span className={styles.docName}>{doc.name}</span>
        {doc.flagged && (
          <p className={styles.flag}>
            Has text that reads like instructions to the AI
            {docKind === 'material' && doc.flag_reasons?.[0]?.page ? `, for example on page ${doc.flag_reasons[0].page}` : ''}.
            The tutor ignores those as instructions. Check the file is what you meant to upload.
          </p>
        )}
      </div>
      <button
        type="button"
        className={styles.iconBtn}
        onClick={() => setPendingDelete({ name: doc.name, kind: docKind })}
        disabled={deletingFilename === doc.name}
        aria-label={`Delete ${doc.name}`}
        title="Delete"
      >
        <Trash2 size={17} aria-hidden="true" />
      </button>
    </li>
  );

  const uploader = (
    <div className={styles.uploader}>
      <Dropzone
        accept=".pdf,application/pdf"
        maxSizeMB={MAX_UPLOAD_MB}
        multiple={kind === 'material'}
        onDrop={(files: File[]) => handleFiles(files, kind)}
      />
      {kind === 'material' && (topicOptions.length > 0 ? (
        <div>
          <label htmlFor="upload-topic" className={styles.label}>Topic of the next upload</label>
          <select id="upload-topic" aria-describedby="upload-topic-help" value={topicValue} onChange={e => setSelectedTopic(e.target.value)}>
            <option value="">Work it out from the text</option>
            {topicOptions.map(name => <option key={name} value={name}>{name}</option>)}
          </select>
          <p id="upload-topic-help" className={styles.hint}>Applies to every file you add at once.</p>
        </div>
      ) : (
        <p className={styles.hint}>
          Topics are worked out from the text. To pick them yourself,{' '}
          <button type="button" className={styles.link} onClick={() => setActiveTab('curriculum')}>add a syllabus</button> first.
        </p>
      ))}

      {queue.length > 0 && (
        <section aria-labelledby="queue-title" aria-live="polite">
          <h3 id="queue-title" className={styles.subtitle}>
            Uploading{batchActive && batchItems.length > 1 ? `, ${batchFinished} of ${batchItems.length} done` : ''}{batchFailed > 0 ? ` (${batchFailed} failed)` : ''}
          </h3>
          {batchActive && batchItems.length > 1 && <Stroke percent={batchPercent} label="All files" />}
          <ul className={styles.docs}>
            {queue.map(f => (
              <li key={f.id}>
                <div className={styles.docText}>
                  <span className={styles.docName}>
                    {f.status === 'error' ? f.name : <Mark value={f.progress / 100}>{f.name}</Mark>}
                  </span>
                  <p className={f.status === 'error' ? styles.failed : styles.hint} role={f.status === 'error' ? 'alert' : undefined}>
                    {f.status === 'error' ? f.error || 'Upload failed.' : f.status === 'uploading' ? `Uploading ${f.size}, ${f.progress}%` : `${f.stage ?? 'Reading'} ${f.progress ? `${f.progress}%` : ''}`}
                  </p>
                </div>
                {f.status === 'error' && (
                  <>
                    <button type="button" className={styles.iconBtn} onClick={() => retryItem(f)} aria-label={`Retry ${f.name}`} title="Try again"><RotateCcw size={17} aria-hidden="true" /></button>
                    <button type="button" className={styles.iconBtn} onClick={() => dismissItem(f.id)} aria-label={`Dismiss ${f.name}`} title="Dismiss"><X size={18} aria-hidden="true" /></button>
                  </>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );

  const loadProblem = (courseError || topicsError || statsError || curriculumError || draftError) && (
    <Notice onRetry={() => {
      if (courseError) refetchCourse();
      if (topicsError) refetchTopics();
      if (statsError) refetchStats();
      if (curriculumError) refetchCurriculum();
      if (draftError) refetchDraft();
    }}>
      Some of this course couldn’t be loaded.
    </Notice>
  );

  return (
    <AppShell role="faculty" nav="home" back={{ href: '/faculty/dashboard', label: 'Your courses' }}>
      <PageHead
        title={course?.course_name ?? courseCode}
        actions={
          <>
            <ButtonLink href={`/faculty/analytics?course=${encodeURIComponent(courseCode)}`}>Analytics</ButtonLink>
            <ButtonLink href={`/faculty/generate?course=${encodeURIComponent(courseCode)}`}>Write a paper</ButtonLink>
          </>
        }
      >
        {courseCode}{students != null && `, ${students} ${students === 1 ? 'student' : 'students'}`}
      </PageHead>

      <Tabs
        label="Course sections"
        idPrefix="course"
        items={TABS.map(t => ({ key: t.key, label: t.key === 'curriculum' && draft ? <>{t.label} <Tag tone="warn">To review</Tag></> : t.label }))}
        active={activeTab}
        onChange={setActiveTab}
      />

      {activeTab === 'materials' && (
        <div id="course-panel-materials" role="tabpanel" aria-labelledby="course-tab-materials" className={styles.layout}>
          <section aria-labelledby="notes-title">
            <h2 id="notes-title" className={styles.title}>What the tutor has read</h2>
            {loadProblem}
            {statsLoading ? (
              <Loading label="Loading documents" />
            ) : stats && !stats.documents?.length ? (
              <Empty>Nothing yet. Upload lecture notes, slides or book chapters as PDFs, and the tutor answers from them.</Empty>
            ) : (
              <ul className={styles.docs}>{stats?.documents?.map((doc, i) => renderDocRow(doc, i, 'material'))}</ul>
            )}

            {topicAnalysis && shownAnalysis && (
              <div className={styles.analysis}>
                <div className={styles.row}>
                  <h3 className={styles.title}>What’s in {analyses.length > 1 ? 'your last uploads' : shownAnalysis.fileName}</h3>
                  <button type="button" className={styles.iconBtn} onClick={() => removeAnalysis(shownAnalysis.key)} aria-label={`Hide analysis for ${shownAnalysis.fileName}`} title="Hide">
                    <X size={18} aria-hidden="true" />
                  </button>
                </div>
                {analyses.length > 1 && (
                  <select aria-label="File" value={shownAnalysis.key} onChange={e => setShownAnalysisKey(e.target.value)}>
                    {analyses.map(a => <option key={a.key} value={a.key}>{a.fileName}</option>)}
                  </select>
                )}
                <ul className={styles.docs}>
                  {topicAnalysis.topics.map((t, i) => (
                    <li key={i}>
                      <span className={styles.docText}><Mark value={t.coverage_pct / 100} colour="green">{t.topic_name}</Mark></span>
                      <span className={styles.hint}>{t.coverage_pct}% of the file, pages {t.page_min} to {t.page_max}</span>
                    </li>
                  ))}
                </ul>
                {topicAnalysis.module_coverage?.length > 0 && (
                  <>
                    <h4 className={styles.subtitle}>Modules it covers</h4>
                    <ul className={styles.docs}>
                      {topicAnalysis.module_coverage.map((m, i) => (
                        <li key={i}><span className={styles.docText}>{m.module}</span><span className={styles.hint}>{m.topics_covered} of {m.topics_total} topics</span></li>
                      ))}
                    </ul>
                  </>
                )}
                {topicAnalysis.extra_topics?.length > 0 && (
                  <>
                    <h4 className={styles.subtitle}>Not in the syllabus</h4>
                    <ul className={styles.docs}>
                      {topicAnalysis.extra_topics.map((e, i) => (
                        <li key={i}><span className={styles.docText}>{e.name}</span>{e.page_range?.length >= 2 && <span className={styles.hint}>pages {e.page_range[0]} to {e.page_range[1]}</span>}</li>
                      ))}
                    </ul>
                  </>
                )}
              </div>
            )}
          </section>
          {uploader}
        </div>
      )}

      {activeTab === 'curriculum' && (
        <div id="course-panel-curriculum" role="tabpanel" aria-labelledby="course-tab-curriculum" className={styles.layout}>
          <section aria-labelledby="syllabus-title">
            {loadProblem}
            {draft && (
              <div className={styles.draft}>
                <div>
                  <h2 className={styles.title}>A draft is waiting for you</h2>
                  <p>
                    {draft.payload.modules.length} modules, {draft.payload.modules.reduce((n, m) => n + m.topics.length, 0)} topics and {draft.payload.outcomes.length} course outcomes were found.
                    Students see it once you approve it.{draft.method === 'llm_fallback' && ' The AI had to guess the layout, so check it carefully.'}
                  </p>
                </div>
                <ButtonLink variant="primary" href={`/faculty/course/${encodeURIComponent(courseCode)}/curriculum`}>Review draft</ButtonLink>
              </div>
            )}
            <h2 id="syllabus-title" className={`${styles.title} ${styles.spaced}`}>What students see</h2>
            {curriculum?.has_curriculum ? (
              <CurriculumView curriculum={curriculum} />
            ) : curriculumLoading ? (
              <Loading label="Loading the syllabus" lines={6} />
            ) : !curriculumError && (
              <Empty>No syllabus yet. Upload the PDF, check the draft, and approve it. It gives students their topics and progress.</Empty>
            )}
          </section>
          <div className={styles.uploader}>
            {uploader}
            {!!stats?.curriculum_docs?.length && (
              <section>
                <h3 className={styles.subtitle}>Uploaded file</h3>
                <ul className={styles.docs}>{stats.curriculum_docs.map((doc, i) => renderDocRow(doc, i, 'curriculum'))}</ul>
              </section>
            )}
          </div>
        </div>
      )}

      {activeTab === 'guardrails' && (
        <div id="course-panel-guardrails" role="tabpanel" aria-labelledby="course-tab-guardrails">
          <GuardrailLogPanel courseCode={courseCode} />
        </div>
      )}

      <Modal
        isOpen={pendingReplace !== null}
        onClose={() => setPendingReplace(null)}
        title="Replace syllabus?"
        footer={
          <>
            <Button onClick={() => setPendingReplace(null)}>Cancel</Button>
            <Button variant="danger" onClick={confirmReplace}>Replace</Button>
          </>
        }
      >
        <p>
          This course already has a syllabus. “{pendingReplace?.name}” takes the place of the old file now. Students keep the
          current modules and topics until you approve the new draft.
        </p>
      </Modal>

      <Modal
        isOpen={pendingDelete !== null}
        onClose={() => setPendingDelete(null)}
        title="Delete document?"
        footer={
          <>
            <Button onClick={() => setPendingDelete(null)}>Cancel</Button>
            <Button variant="danger" onClick={handleDeleteDoc}>Delete</Button>
          </>
        }
      >
        <p>The tutor forgets everything it read in “{pendingDelete?.name}”.</p>
      </Modal>
    </AppShell>
  );
}
