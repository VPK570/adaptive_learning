import { api } from './client';
import type { OpenQuiz } from './quiz';
import type { CourseUnits, ExamName, Exams, ReportedItem, ReportReason, RewardSummary, Roadmap, UnitCards, UnitCardsRun, UnitContent, UnitEdit, UnitItemEdit } from './types';

const course = (code: string) => `/courses/${encodeURIComponent(code)}`;
const unit = (code: string, id: string) => `${course(code)}/units/${encodeURIComponent(id)}`;
/** Writing a new item takes the model a while. */
const REMAKE_TIMEOUT_MS = 150_000;

export const roadmapApi = {
  // Faculty
  units: (code: string) => api.get<CourseUnits>(`${course(code)}/units`).then(r => r.data),
  split: (code: string) => api.post<CourseUnits>(`${course(code)}/units/split`).then(r => r.data),
  saveModule: (code: string, moduleNo: number, units: UnitEdit[]) =>
    api.put<CourseUnits>(`${course(code)}/modules/${moduleNo}/units`, { units }).then(r => r.data),
  publish: (code: string, moduleNo: number) => api.post<CourseUnits>(`${course(code)}/modules/${moduleNo}/publish`).then(r => r.data),
  exams: (code: string) => api.get<Exams>(`${course(code)}/exams`).then(r => r.data),
  saveExam: (code: string, name: ExamName, modules: number[], confirmed: boolean) =>
    api.put<Exams>(`${course(code)}/exams/${name}`, { modules, confirmed }).then(r => r.data),
  content: (code: string, unitId: string) => api.get<UnitContent>(`${unit(code, unitId)}/content`).then(r => r.data),
  makeContent: (code: string, unitId: string) => api.post<UnitContent>(`${unit(code, unitId)}/content`).then(r => r.data),
  editItem: (code: string, unitId: string, itemId: string, values: UnitItemEdit) =>
    api.put<UnitContent>(`${unit(code, unitId)}/items/${encodeURIComponent(itemId)}`, values).then(r => r.data),
  deleteItem: (code: string, unitId: string, itemId: string) =>
    api.delete<UnitContent>(`${unit(code, unitId)}/items/${encodeURIComponent(itemId)}`).then(r => r.data),
  remakeItem: (code: string, unitId: string, itemId: string) =>
    api.post<UnitContent>(`${unit(code, unitId)}/items/${encodeURIComponent(itemId)}/remake`, null, { timeout: REMAKE_TIMEOUT_MS }).then(r => r.data),
  reports: (code: string) => api.get<ReportedItem[]>(`${course(code)}/reports`).then(r => r.data),
  /** The card or question is fine as it is. */
  dismissReports: (code: string, itemId: string) =>
    api.post<ReportedItem[]>(`${course(code)}/reports/${encodeURIComponent(itemId)}/dismiss`).then(r => r.data),
  // Students
  /** `fixed`: faculty have changed it since the student got it. */
  report: (code: string, itemId: string, reason: ReportReason, note: string) =>
    api.post<{ status: 'sent' | 'fixed' }>(`${course(code)}/items/${encodeURIComponent(itemId)}/report`, { reason, note }).then(r => r.data),
  /** The items this student has reported. */
  myReports: (code: string) => api.get<string[]>(`${course(code)}/reports/mine`).then(r => r.data),
  get: (code: string) => api.get<Roadmap>(`${course(code)}/roadmap`).then(r => r.data),
  doneReading: (code: string, unitId: string) =>
    api.post<Roadmap>(`${unit(code, unitId)}/read`).then(r => r.data),
  /** Where the student is in the unit's flashcards; the first call starts round 1. */
  cards: (code: string, unitId: string) => api.get<UnitCards>(`${unit(code, unitId)}/flashcards`).then(r => r.data),
  rateCard: (code: string, unitId: string, rating: { lap: number; position: number; known: boolean; latency_ms: number; item_id: string; rev: number }) =>
    api.post<UnitCardsRun & { rewards: RewardSummary | null }>(`${unit(code, unitId)}/flashcards/rate`, rating).then(r => r.data),
  /** Round 2, or with `redo` the wrong cards of the lap that was just finished. */
  nextCards: (code: string, unitId: string, after: number, redo: boolean) =>
    api.post<UnitCardsRun>(`${unit(code, unitId)}/flashcards/next`, { after, redo }).then(r => r.data),
  /** The quiz of a unit: the one left open, or a new attempt. With `skip` the one that can skip the unit. */
  startQuiz: (code: string, unitId: string, skip = false) =>
    api.post<({ status: 'ready' } & OpenQuiz) | { status: 'making' | 'failed' }>(`${unit(code, unitId)}/${skip ? 'skip' : 'quiz'}`).then(r => r.data),
};
