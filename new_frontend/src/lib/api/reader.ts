import { api } from './client';
import type { Highlight, Unit } from './types';

export const readerApi = {
  getUnit: (courseCode: string, unitId: string) =>
    api.get<Unit>(`/courses/${encodeURIComponent(courseCode)}/units/${encodeURIComponent(unitId)}`).then(r => r.data),
  listHighlights: (courseCode: string) =>
    api.get<Highlight[]>('/students/me/highlights', { params: { course_code: courseCode } }).then(r => r.data),
  saveHighlight: (courseCode: string, highlight: Omit<Highlight, 'id'>) =>
    api.post<Highlight>('/students/me/highlights', { ...highlight, course_code: courseCode }).then(r => r.data),
  deleteHighlight: (id: string) => api.delete(`/students/me/highlights/${encodeURIComponent(id)}`).then(r => r.data),
};
