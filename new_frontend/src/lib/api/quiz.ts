import { api } from './client';
import type { AnswerResult, GeneratedQuiz, QuizQuestion, QuizRequest, QuizResult, ReviewQueue, SaveQuizRequest, SaveQuizResponse, SavedQuiz } from './types';

// Generation can take well over a minute for 20 questions; the default client timeout is shorter.
const GENERATE_TIMEOUT_MS = 150_000;

/** A row of quiz history. The server never sends the questions here (they hold the answer key). */
export type SavedQuizSummary = Omit<SavedQuiz, 'questions'> & {
  question_count?: number;
  /** The first attempt this row's retake chain started from; rows with the same root are one quiz. */
  root_id?: string;
  retake?: boolean;
  avg_latency_ms?: number | null;
};

/** An unsaved quiz that can be resumed. Answered questions carry their result and key; others carry none. */
export interface OpenQuizSummary {
  quiz_id: string;
  course_code: string;
  topic: string;
  adaptive: boolean;
  /** A repeat of a saved quiz, not a first attempt. */
  retake?: boolean;
  /** Can skip a unit (#207). */
  skip?: boolean;
  reason?: string | null;
  bloom_levels?: number[];
  answered: number;
  total: number;
  created_at?: string | null;
}

export interface OpenQuiz extends OpenQuizSummary {
  questions: QuizQuestion[];
}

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
  answer: (quizId: string, qIndex: number, answerIndex: number, latencyMs?: number, rev?: number) =>
    api.post<AnswerResult>('/quiz/answer', {
      quiz_id: quizId, q_index: qIndex, answer_index: answerIndex, latency_ms: latencyMs, rev,
    }).then(r => r.data),
  /** The server grades against its stored answer key; score/is_correct from the client are ignored. */
  save: (data: SaveQuizRequest) => api.post<SaveQuizResponse>('/quiz/save', data).then(r => r.data),
  listSaved: (course: string) => api.get<SavedQuizSummary[]>('/quiz/saved', { params: { course } }).then(r => r.data),
  /** Questions of a saved quiz (no answer key), for a read-only preview. */
  getSaved: (id: string) => api.get<SavedQuizQuestions>(`/quiz/saved/${encodeURIComponent(id)}`).then(r => r.data),
  /** The results of a quiz that was handed in, with the answers. */
  getResult: (id: string) => api.get<QuizResult>(`/quiz/saved/${encodeURIComponent(id)}/result`).then(r => r.data),
  /** Start a retake: a fresh server-side attempt whose answers lock like a first attempt's. */
  startRetake: (id: string) =>
    api.post<SavedQuizQuestions>(`/quiz/saved/${encodeURIComponent(id)}/retake`).then(r => r.data),
  /** The latest unsaved quiz of the course (last 24 hours), or null. */
  latestOpen: (course: string) => api.get<OpenQuizSummary | null>('/quiz/open', { params: { course } }).then(r => r.data),
  /** An unsaved quiz with the answers given so far, to resume it after a refresh. */
  getOpen: (id: string) => api.get<OpenQuiz>(`/quiz/open/${encodeURIComponent(id)}`).then(r => r.data),
  discardOpen: (id: string) => api.delete<{ status: string }>(`/quiz/open/${encodeURIComponent(id)}`).then(r => r.data),
  deleteSaved: (id: string) => api.delete<{ status: string }>(`/quiz/saved/${encodeURIComponent(id)}`).then(r => r.data),
  reviewQueue: (courseCode: string) =>
    api.get<ReviewQueue>('/review/due', { params: { course_code: courseCode } }).then(r => r.data),
};
