import { api } from './client';
import type { QuizAnswerRequest, QuizAnswerResult, QuizRequest, QuizSession, SaveQuizRequest, SaveQuizResponse, SavedQuiz } from './types';

export const quizApi = {
  generate: (data: QuizRequest) => api.post<QuizSession>('/quiz', data).then(r => r.data),
  answer: (quizId: string, data: QuizAnswerRequest) =>
    api.post<QuizAnswerResult>(`/quiz/${encodeURIComponent(quizId)}/answer`, data).then(r => r.data),
  save: (data: SaveQuizRequest) => api.post<SaveQuizResponse>('/quiz/save', data).then(r => r.data),
  retake: (quizId: string) => api.post<QuizSession>(`/quiz/${encodeURIComponent(quizId)}/retake`).then(r => r.data),
  listSaved: (course: string) => api.get<SavedQuiz[]>('/quiz/saved', { params: { course } }).then(r => r.data),
  deleteSaved: (id: string) => api.delete<{ status: string }>(`/quiz/saved/${id}`).then(r => r.data),
};
