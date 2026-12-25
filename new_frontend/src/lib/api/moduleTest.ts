import { api } from './client';
import type { TestQuestionEdit, TestPaper } from './types';

const test = (code: string, moduleNo: number) => `/courses/${encodeURIComponent(code)}/modules/${moduleNo}/test`;
const question = (code: string, moduleNo: number, id: string) => `${test(code, moduleNo)}/paper/questions/${encodeURIComponent(id)}`;
/** Writing a new question takes the model a while. */
const REMAKE_TIMEOUT_MS = 150_000;

export const moduleTestApi = {
  // Faculty: every change answers with the whole paper.
  paper: (code: string, no: number) => api.get<TestPaper>(`${test(code, no)}/paper`).then(r => r.data),
  make: (code: string, no: number) => api.post<TestPaper>(`${test(code, no)}/paper`).then(r => r.data),
  publish: (code: string, no: number, published: boolean) =>
    api.post<TestPaper>(`${test(code, no)}/paper/${published ? 'publish' : 'unpublish'}`).then(r => r.data),
  edit: (code: string, no: number, id: string, values: TestQuestionEdit) => api.put<TestPaper>(question(code, no, id), values).then(r => r.data),
  remove: (code: string, no: number, id: string) => api.delete<TestPaper>(question(code, no, id)).then(r => r.data),
  remake: (code: string, no: number, id: string) =>
    api.post<TestPaper>(`${question(code, no, id)}/remake`, null, { timeout: REMAKE_TIMEOUT_MS }).then(r => r.data),
  /** Both count for every student, also those who have handed in. */
  correctKey: (code: string, no: number, id: string, correct_index: number) =>
    api.post<TestPaper>(`${question(code, no, id)}/key`, { correct_index }).then(r => r.data),
  cancel: (code: string, no: number, id: string) => api.post<TestPaper>(`${question(code, no, id)}/cancel`).then(r => r.data),
};
