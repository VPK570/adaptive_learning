import { api } from './client';
import type { AxiosProgressEvent } from 'axios';
import type { CurriculumDraft, CurriculumDraftPayload } from './types';

/** Must match MAX_FILE_SIZE in backend/app/validation.py. */
export const MAX_UPLOAD_BYTES = 15 * 1024 * 1024;

export interface IngestTaskProgress {
  stage?: string;
  done?: number;
  total?: number;
  percent?: number;
  /** Human-readable stage text sent by newer workers. */
  message?: string;
  images_done?: number;
  images_total?: number;
}

/** Shape of GET /tasks/{id} (backend/app/routers/tasks.py). */
export interface IngestTaskStatus {
  task_id: string;
  /** Celery state: PENDING, STARTED, PROGRESS, RETRY, SUCCESS, FAILURE, REVOKED, or EXPIRED */
  status: string;
  result: (Record<string, unknown> & { status?: string; topic_analysis?: unknown }) | null;
  error: string | null;
  progress: IngestTaskProgress | null;
}

export interface IngestQueued {
  task_id: string;
  status: string;
}

function upload(
  method: 'post' | 'put', path: string, file: File, courseCode: string, topic: string,
  onProgress?: (pct: number) => void, topicId?: string,
) {
  const formData = new FormData();
  formData.append('file', file);
  formData.append('course_code', courseCode);
  formData.append('topic', topic);
  if (topicId) formData.append('topic_id', topicId);
  return api.request<IngestQueued>({
    method,
    url: path,
    data: formData,
    headers: { 'Content-Type': 'multipart/form-data' },
    onUploadProgress: onProgress ? (e: AxiosProgressEvent) => {
      if (e.total) onProgress(Math.round((e.loaded / e.total) * 100));
    } : undefined,
  }).then(r => r.data);
}

export const ingestionApi = {
  pollTask: (taskId: string) =>
    api.get<IngestTaskStatus>(`/tasks/${taskId}`).then(r => r.data),
  /** `topicId` (a curriculum topic id) tags the upload; the backend resolves it to the topic name. */
  ingestPdf: (file: File, courseCode: string, topic: string = '', onProgress?: (pct: number) => void, topicId?: string) =>
    upload('post', '/ingest', file, courseCode, topic, onProgress, topicId),
  // POST answers 409 {detail, replace_endpoint} when the course already has a curriculum.
  uploadCurriculum: (file: File, courseCode: string, topic: string = '', onProgress?: (pct: number) => void) =>
    upload('post', '/curriculum', file, courseCode, topic, onProgress),
  replaceCurriculum: (file: File, courseCode: string, topic: string = '', onProgress?: (pct: number) => void) =>
    upload('put', '/curriculum', file, courseCode, topic, onProgress),
  getCurriculumDraft: (courseCode: string) =>
    api.get<CurriculumDraft | null>('/curriculum/draft', { params: { course_code: courseCode } }).then(r => r.data ?? null),
  saveCurriculumDraft: (draftId: string, payload: CurriculumDraftPayload) =>
    api.put('/curriculum/draft', { draft_id: draftId, payload }).then(r => r.data),
  approveCurriculumDraft: (draftId: string, payload?: CurriculumDraftPayload) =>
    api.post('/curriculum/approve', { draft_id: draftId, payload }).then(r => r.data),
  rejectCurriculumDraft: (draftId: string) =>
    api.post('/curriculum/reject', { draft_id: draftId }).then(r => r.data),
  deleteMaterial: (courseCode: string, filename: string) =>
    api.delete(`/materials/${courseCode}`, { params: { filename } }).then(r => r.data),
  deleteCurriculum: (courseCode: string, filename: string) =>
    api.delete(`/curriculum/${courseCode}`, { params: { filename } }).then(r => r.data),
};
