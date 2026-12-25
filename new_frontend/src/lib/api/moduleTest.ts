import { api } from './client';
import type { AnswerEdit, FacultyScript, SavedAnswers, ScriptList, StepReward, StudentTest, TestPaper, TestQuestionEdit, TestReport } from './types';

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
  scripts: (code: string, no: number) => api.get<ScriptList>(`${test(code, no)}/scripts`).then(r => r.data),
  script: (code: string, no: number, script: string) => api.get<FacultyScript>(`${test(code, no)}/scripts/${encodeURIComponent(script)}`).then(r => r.data),
  /** `points`: marks per marking point. `seen`: the marks they replace. */
  setMarks: (code: string, no: number, script: string, id: string, body: { points: number[]; note: string; seen: number | null }) =>
    api.put<FacultyScript>(`${test(code, no)}/scripts/${encodeURIComponent(script)}/questions/${encodeURIComponent(id)}`, body).then(r => r.data),
  // Students
  get: (code: string, no: number) => api.get<StudentTest>(test(code, no)).then(r => r.data),
  start: (code: string, no: number) => api.post<StudentTest>(`${test(code, no)}/start`).then(r => r.data),
  save: (code: string, no: number, answers: AnswerEdit[]) =>
    api.put<{ saved: SavedAnswers }>(`${test(code, no)}/answers`, { answers }, { timeout: 20_000 }).then(r => r.data),
  /** With answers that aren't saved yet. Not `submitted` when one of them is older than what is stored. */
  submit: (code: string, no: number, answers: AnswerEdit[]) =>
    api.post<{ submitted: boolean; saved: SavedAnswers; step_reward: StepReward | null }>(`${test(code, no)}/submit`, { answers }).then(r => r.data),
  report: (code: string, no: number) => api.get<TestReport>(`${test(code, no)}/report`).then(r => r.data),
  recheck: (code: string, no: number, id: string, reason: string) =>
    api.post<TestReport>(`${test(code, no)}/report/questions/${encodeURIComponent(id)}/recheck`, { reason }).then(r => r.data),
};
