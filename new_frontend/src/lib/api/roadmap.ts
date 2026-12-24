import { api } from './client';
import type { CourseUnits, ExamName, Exams, Roadmap, UnitEdit } from './types';

const course = (code: string) => `/courses/${encodeURIComponent(code)}`;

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
  // Students
  get: (code: string) => api.get<Roadmap>(`${course(code)}/roadmap`).then(r => r.data),
  doneReading: (code: string, unitId: string) =>
    api.post<Roadmap>(`${course(code)}/units/${encodeURIComponent(unitId)}/read`).then(r => r.data),
};
