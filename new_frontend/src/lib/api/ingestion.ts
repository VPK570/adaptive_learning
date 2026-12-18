import { api } from './client';
import type { AxiosProgressEvent } from 'axios';
import type { CurriculumDraft, CurriculumDraftPayload } from './types';

export const ingestionApi = {
  pollTask: (taskId: string) =>
    api.get(`/tasks/${taskId}`).then(r => r.data),
  ingestPdf: (file: File, courseCode: string, topic: string = '', onProgress?: (pct: number) => void) => {
    const formData = new FormData();
    formData.append('file', file);
    formData.append('course_code', courseCode);
    formData.append('topic', topic);
    return api.post('/ingest', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      onUploadProgress: onProgress ? (e: AxiosProgressEvent) => {
        if (e.total) onProgress(Math.round((e.loaded / e.total) * 100));
      } : undefined,
    }).then(r => r.data);
  },
  // POST answers 409 {detail, replace_endpoint} when the course already has a curriculum.
  uploadCurriculum: (file: File, courseCode: string, topic: string = '', onProgress?: (pct: number) => void) =>
    sendCurriculum('post', file, courseCode, topic, onProgress),
  replaceCurriculum: (file: File, courseCode: string, topic: string = '', onProgress?: (pct: number) => void) =>
    sendCurriculum('put', file, courseCode, topic, onProgress),
  getCurriculumDraft: (courseCode: string) =>
    api.get<CurriculumDraft>('/curriculum/draft', { params: { course_code: courseCode } }).then(r => r.data),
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

function sendCurriculum(
  method: 'post' | 'put', file: File, courseCode: string, topic: string, onProgress?: (pct: number) => void,
) {
  const formData = new FormData();
  formData.append('file', file);
  formData.append('course_code', courseCode);
  formData.append('topic', topic);
  return api.request({
    method,
    url: '/curriculum',
    data: formData,
    headers: { 'Content-Type': 'multipart/form-data' },
    onUploadProgress: onProgress ? (e: AxiosProgressEvent) => {
      if (e.total) onProgress(Math.round((e.loaded / e.total) * 100));
    } : undefined,
  }).then(r => r.data);
}
