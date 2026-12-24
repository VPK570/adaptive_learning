import { api } from './client';
import type { Analytics, ClassMastery, StudentStats, StudyPlan } from './types';

export type QuestionLogRow = NonNullable<Analytics['recent_questions']>[number];

export const analyticsApi = {
  getMyStats: (signal?: AbortSignal) => api.get<StudentStats>('/students/me/stats', { signal }).then(r => r.data),
  getStudyPlan: (courseCode: string) => api.get<StudyPlan>('/students/me/study-plan', { params: { course_code: courseCode } }).then(r => r.data),
  getMy: (courseCode: string, signal?: AbortSignal) => api.get<Analytics>('/analytics/me', { params: { course_code: courseCode }, signal }).then(r => r.data),
  get: (courseCode: string, signal?: AbortSignal) => api.get<Analytics>('/analytics', { params: { course_code: courseCode }, signal }).then(r => r.data),
  getClassMastery: (courseCode: string) => api.get<ClassMastery>('/analytics/mastery', { params: { course_code: courseCode } }).then(r => r.data),
  getUnanswered: (courseCode: string, signal?: AbortSignal) => api.get('/analytics/unanswered', { params: { course_code: courseCode }, signal }).then(r => r.data),
  getCoverage: (courseCode: string, signal?: AbortSignal) => api.get('/analytics/coverage', { params: { course_code: courseCode }, signal }).then(r => r.data),
  getQuestions: (courseCode: string, signal?: AbortSignal) => api.get<QuestionLogRow[]>('/questions', { params: { course_code: courseCode }, signal }).then(r => r.data ?? []),
};
