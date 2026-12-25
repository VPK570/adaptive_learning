import { api } from './client';
import type { ModuleRevision, PracticeRound, RevisionNotes, RevisionSubject, RewardSummary, SubjectGoal } from './types';

const revision = (code: string, no: number) => `/courses/${encodeURIComponent(code)}/modules/${no}/revision`;
type Practised = { round: PracticeRound; rewards: RewardSummary | null };

export const revisionApi = {
  goals: () => api.get<{ subjects: SubjectGoal[] }>('/students/me/goals').then(r => r.data.subjects),
  overview: () => api.get<{ subjects: RevisionSubject[] }>('/students/me/revision').then(r => r.data.subjects),
  module: (code: string, no: number) => api.get<ModuleRevision>(revision(code, no)).then(r => r.data),
  /** The round the student is in, or null. */
  round: (code: string, no: number) => api.get<{ round: PracticeRound | null }>(`${revision(code, no)}/practice`).then(r => r.data.round),
  /** Go on with the open round, or start one: with these questions, else with the most urgent. */
  start: (code: string, no: number, keys?: string[]) =>
    api.post<{ round: PracticeRound }>(`${revision(code, no)}/practice`, keys ? { keys } : {}).then(r => r.data.round),
  /** Only its reply has the correct answer. */
  answer: (code: string, no: number, body: { round: number; position: number; version: string; choice?: number; text?: string; latency_ms: number }) =>
    api.post<Practised>(`${revision(code, no)}/practice/answer`, body).then(r => r.data),
  /** How it went, by the student: `known` for a card, for a written question the points that were made. */
  rate: (code: string, no: number, body: { round: number; position: number; known?: boolean; points?: boolean[] }) =>
    api.post<Practised>(`${revision(code, no)}/practice/rate`, body).then(r => r.data),
  notes: (code: string, no: number) => api.get<RevisionNotes>(`${revision(code, no)}/notes`).then(r => r.data),
  /** Have them written, or written again when there are new mistakes. */
  writeNotes: (code: string, no: number) => api.post<RevisionNotes>(`${revision(code, no)}/notes`).then(r => r.data),
};
