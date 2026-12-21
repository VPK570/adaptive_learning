import { api } from './client';
import type { Flashcard, FlashcardRequest, FlashcardReviewRequest, FlashcardReviewResponse, RecordFlashcardRequest, RecordFlashcardResponse, SaveFlashcardRequest, SavedFlashcardSet } from './types';

const GENERATE_TIMEOUT_MS = 150_000;

export const flashcardsApi = {
  // Generation can take well over a minute; the default client timeout is shorter.
  generate: (data: FlashcardRequest, signal?: AbortSignal) =>
    api.post<Flashcard[]>('/flashcards', data, { timeout: GENERATE_TIMEOUT_MS, signal }).then(r => r.data),
  save: (data: SaveFlashcardRequest) => api.post<{ id: string; status: string }>('/flashcards/save', data).then(r => r.data),
  listSaved: (course: string) => api.get<SavedFlashcardSet[]>('/flashcards/saved', { params: { course } }).then(r => r.data),
  deleteSaved: (id: string) => api.delete<{ status: string }>(`/flashcards/saved/${id}`).then(r => r.data),
  /** One card, as the student rates it (logged per card, mastery + XP on the server). */
  review: (id: string, data: FlashcardReviewRequest) =>
    api.post<FlashcardReviewResponse>(`/flashcards/saved/${id}/review`, data).then(r => r.data),
  record: (id: string, data: RecordFlashcardRequest) => api.post<RecordFlashcardResponse>(`/flashcards/saved/${id}/record`, data).then(r => r.data),
};
