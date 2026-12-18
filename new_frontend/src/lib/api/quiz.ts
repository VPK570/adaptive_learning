import { api } from './client';
import type { AnswerResult, GeneratedQuiz, QuizRequest, ReviewQueue, SaveQuizRequest, SaveQuizResponse, SavedQuiz } from './types';

export const quizApi = {
  generate: (data: QuizRequest) => api.post<GeneratedQuiz>('/quiz', data).then(r => r.data),
  /** Topic and Bloom levels chosen by the learner model (due review, next ready topic, weakest topic). */
  adaptive: (courseCode: string, count = 5) =>
    api.post<GeneratedQuiz>('/quiz/adaptive', { course_code: courseCode, count }).then(r => r.data),
  /** Grades one question and reveals its key; on a first attempt the first answer is locked server-side. */
  answer: (quizId: string, qIndex: number, answerIndex: number) =>
    api.post<AnswerResult>('/quiz/answer', { quiz_id: quizId, q_index: qIndex, answer_index: answerIndex }).then(r => r.data),
  /** The server grades against its stored answer key; score/is_correct from the client are ignored. */
  save: (data: SaveQuizRequest) => api.post<SaveQuizResponse>('/quiz/save', data).then(r => r.data),
  listSaved: (course: string) => api.get<SavedQuiz[]>('/quiz/saved', { params: { course } }).then(r => r.data),
  deleteSaved: (id: string) => api.delete<{ status: string }>(`/quiz/saved/${id}`).then(r => r.data),
  reviewQueue: (courseCode: string) =>
    api.get<ReviewQueue>('/review/due', { params: { course_code: courseCode } }).then(r => r.data),
};
