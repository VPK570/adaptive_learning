import { useAuthStore } from '@/lib/store/authStore';
import { api } from './client';
import type { Analytics, ClassMastery, StudentStats, StudyActivity, StudyPlan, StudyTime } from './types';

export type QuestionLogRow = NonNullable<Analytics['recent_questions']>[number];

export const analyticsApi = {
  getMyStats: (signal?: AbortSignal) => api.get<StudentStats>('/students/me/stats', { signal }).then(r => r.data),
  getStudyPlan: (courseCode: string) => api.get<StudyPlan>('/students/me/study-plan', { params: { course_code: courseCode } }).then(r => r.data),
  /** With 0 days: all the time there is. */
  getStudyTime: (days: number) => api.get<StudyTime>('/students/me/study-time', { params: { days } }).then(r => r.data),
  /** Sent while a page closes too, which needs fetch with keepalive. A lost report is not worth an error. */
  reportStudyTime: (courseCode: string, activity: StudyActivity, seconds: number) => {
    const { token } = useAuthStore.getState();
    if (!token) return;
    fetch('/students/me/study-time', {
      method: 'POST',
      keepalive: true,
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      body: JSON.stringify({ course_code: courseCode, activity, seconds }),
    }).catch(() => {});
  },
  getMy: (courseCode: string, signal?: AbortSignal) => api.get<Analytics>('/analytics/me', { params: { course_code: courseCode }, signal }).then(r => r.data),
  get: (courseCode: string, signal?: AbortSignal) => api.get<Analytics>('/analytics', { params: { course_code: courseCode }, signal }).then(r => r.data),
  getClassMastery: (courseCode: string) => api.get<ClassMastery>('/analytics/mastery', { params: { course_code: courseCode } }).then(r => r.data),
  getUnanswered: (courseCode: string, signal?: AbortSignal) => api.get('/analytics/unanswered', { params: { course_code: courseCode }, signal }).then(r => r.data),
  getCoverage: (courseCode: string, signal?: AbortSignal) => api.get('/analytics/coverage', { params: { course_code: courseCode }, signal }).then(r => r.data),
  getQuestions: (courseCode: string, signal?: AbortSignal) => api.get<QuestionLogRow[]>('/questions', { params: { course_code: courseCode }, signal }).then(r => r.data ?? []),
};
