import { api } from './client';
import type { AnswerResult, GeneratedQuiz, QuizQuestion, QuizRequest, ReviewQueue, SaveQuizRequest, SaveQuizResponse, SavedQuiz } from './types';

// Generation can take well over a minute for 20 questions; the default client timeout is shorter.
const GENERATE_TIMEOUT_MS = 150_000;

/** A row of quiz history. The server never sends the questions here (they hold the answer key). */
export type SavedQuizSummary = Omit<SavedQuiz, 'questions'> & { question_count?: number };

/** A saved quiz's questions for a retake, without the answer key (revealed per answer by /quiz/answer). */
export interface SavedQuizQuestions {
  quiz_id: string;
  topic: string;
  bloom_levels?: number[];
  questions: QuizQuestion[];
}

export const quizApi = {
  generate: (data: QuizRequest, signal?: AbortSignal) =>
    api.post<GeneratedQuiz>('/quiz', data, { timeout: GENERATE_TIMEOUT_MS, signal }).then(r => r.data),
  /** Topic and Bloom levels chosen by the learner model (due review, next ready topic, weakest topic). */
  adaptive: (courseCode: string, count = 5, signal?: AbortSignal) =>
    api.post<GeneratedQuiz>('/quiz/adaptive', { course_code: courseCode, count }, { timeout: GENERATE_TIMEOUT_MS, signal })
      .then(r => r.data),
  /** Grades one question and reveals its key; the first answer to each question is locked server-side. */
  answer: (quizId: string, qIndex: number, answerIndex: number) =>
    api.post<AnswerResult>('/quiz/answer', { quiz_id: quizId, q_index: qIndex, answer_index: answerIndex }).then(r => r.data),
  /** The server grades against its stored answer key; score/is_correct from the client are ignored. */
  save: (data: SaveQuizRequest) => api.post<SaveQuizResponse>('/quiz/save', data).then(r => r.data),
  listSaved: (course: string) => api.get<SavedQuizSummary[]>('/quiz/saved', { params: { course } }).then(r => r.data),
  /** Questions of a saved quiz (no answer key), for a read-only preview. */
  getSaved: (id: string) => api.get<SavedQuizQuestions>(`/quiz/saved/${encodeURIComponent(id)}`).then(r => r.data),
  /** Start a retake: a fresh server-side attempt whose answers lock like a first attempt's. */
  startRetake: (id: string) =>
    api.post<SavedQuizQuestions>(`/quiz/saved/${encodeURIComponent(id)}/retake`).then(r => r.data),
  deleteSaved: (id: string) => api.delete<{ status: string }>(`/quiz/saved/${encodeURIComponent(id)}`).then(r => r.data),
  reviewQueue: (courseCode: string) =>
    api.get<ReviewQueue>('/review/due', { params: { course_code: courseCode } }).then(r => r.data),
};
