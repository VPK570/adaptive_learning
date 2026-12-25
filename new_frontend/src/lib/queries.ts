import { useCallback, useState } from 'react';
import { useSearchParams } from 'next/navigation';
import { useQuery } from '@tanstack/react-query';
import { analyticsApi } from './api/analytics';
import { coursesApi } from './api/courses';
import { quizApi } from './api/quiz';
import { moduleTestApi } from '@/lib/api/moduleTest';
import { revisionApi } from './api/revision';
import { roadmapApi } from './api/roadmap';
import type { NoteSource, PlanItem } from './api/types';

export const useCourses = () => useQuery({
  queryKey: ['courses'],
  queryFn: ({ signal }) => coursesApi.list(signal),
  staleTime: 30_000,
});

export const useMyStats = () => useQuery({
  queryKey: ['my-stats'],
  queryFn: ({ signal }) => analyticsApi.getMyStats(signal),
  staleTime: 30_000,
  refetchOnWindowFocus: true,
});

/** Topics due for review and the next one to practise. Under 'analytics' so refreshRewards() refetches it. */
export const reviewQueueQuery = (courseCode: string) => ({
  queryKey: ['analytics', 'review', courseCode],
  queryFn: () => quizApi.reviewQueue(courseCode),
  staleTime: 60_000,
});

/** What to do next in a course, in order. */
export const studyPlanQuery = (courseCode: string) => ({
  queryKey: ['analytics', 'plan', courseCode],
  queryFn: () => analyticsApi.getStudyPlan(courseCode),
  staleTime: 60_000,
});

/** Every topic of a course with this student's mastery. */
export const courseMapQuery = (courseCode: string) => ({
  queryKey: ['analytics', 'map', courseCode],
  queryFn: () => coursesApi.getStudentMap(courseCode),
  staleTime: 30_000,
});

const LAST_COURSE = 'student:lastCourse';

export function lastCourse(): string {
  try { return localStorage.getItem(LAST_COURSE) ?? ''; } catch { return ''; }
}

export function rememberCourse(code: string) {
  try { localStorage.setItem(LAST_COURSE, code); } catch { /* storage blocked: the choice lasts for this page */ }
}

/** Change the query string without a navigation; useSearchParams follows. Null or [] removes a parameter. */
export function setUrlParams(changes: Record<string, string | string[] | null>) {
  const params = new URLSearchParams(window.location.search);
  for (const [key, value] of Object.entries(changes)) {
    params.delete(key);
    for (const v of [value ?? []].flat()) if (v) params.append(key, v);
  }
  const query = params.toString();
  const url = window.location.pathname + (query ? `?${query}` : '');
  if (url !== window.location.pathname + window.location.search) window.history.replaceState(null, '', url);
}

/**
 * The chosen course: the one just picked, else ?course=, else the one used last, else the first.
 * The pick is kept in state too, because useSearchParams only catches up with the URL a moment later.
 */
export function useCourseChoice(courses: { course_code: string }[]) {
  const param = useSearchParams().get('course') ?? '';
  const [picked, setPicked] = useState('');
  const wanted = [picked, param, lastCourse()].find(code => code && courses.some(c => c.course_code === code));
  const choose = useCallback((next: string) => {
    setPicked(next);
    rememberCourse(next);
    setUrlParams({ course: next, topic: null, level: null });
  }, []);
  return [wanted ?? courses[0]?.course_code ?? '', choose] as const;
}

/** The approved curriculum; its topics fill the topic pickers (see lib/topics.ts). */
export const curriculumQuery = (courseCode: string) => ({
  queryKey: ['curriculum', courseCode],
  queryFn: () => coursesApi.getCurriculum(courseCode),
  staleTime: 30_000,
});

export const topicsQuery = (courseCode: string) => ({
  queryKey: ['topics', courseCode],
  queryFn: () => coursesApi.getStructuredTopics(courseCode),
  staleTime: 30_000,
});

export const practiceHref = (course: string, topic: string) =>
  `/student/quiz?course=${encodeURIComponent(course)}&topic=${encodeURIComponent(topic)}`;

/** Where a study plan step is done, and the name of its button. */
export function planAction(course: string, item: PlanItem): { href: string; label: string } {
  const query = `course=${encodeURIComponent(course)}&topic=${encodeURIComponent(item.topic)}`;
  if (item.action === 'chat') {
    return { href: `${courseHref(course)}?ask=${encodeURIComponent(`Explain ${item.topic} from the beginning`)}`, label: 'Ask the tutor' };
  }
  if (item.action === 'flashcards') return { href: `/student/flashcards?${query}`, label: 'Make flashcards' };
  return { href: `/student/quiz?${query}${item.bloom_levels.map(l => `&level=${l}`).join('')}`, label: 'Practise' };
}

export const courseHref = (course: string) => `/student/courses/${encodeURIComponent(course)}`;

/** The PDF reader, at a page of a document of the course's notes. */
export const readerHref = (course: string, document: string, page = 1) =>
  `${courseHref(course)}/read?doc=${encodeURIComponent(document)}&page=${page}`;

/**
 * The place in the notes that explains an answer (#205). The reader marks the quote on page `mark`, which
 * stays when `page` follows the reading, and goes back to `back`. Use <SourceLink>, which fills that in.
 */
export const sourceHref = (course: string, source: NoteSource, back: string) =>
  `${readerHref(course, source.document, source.page)}&mark=${source.page}${source.quote ? `&quote=${encodeURIComponent(source.quote)}` : ''}&back=${encodeURIComponent(back)}`;

/** A unit's pages in the reader, which goes back to the same roadmap afterwards. */
export const unitHref = (course: string, unit: string, exam?: string | null) =>
  `${courseHref(course)}/read?unit=${encodeURIComponent(unit)}${exam ? `&exam=${exam}` : ''}`;

export const unitCardsHref = (course: string, unit: string, exam?: string | null) =>
  `${courseHref(course)}/flashcards?unit=${encodeURIComponent(unit)}${exam ? `&exam=${exam}` : ''}`;

export const unitQuizHref = (course: string, unit: string, exam?: string | null) =>
  `/student/quiz?course=${encodeURIComponent(course)}&unit=${encodeURIComponent(unit)}${exam ? `&exam=${exam}` : ''}`;

/** "I already know this": the quiz that can skip the unit. */
export const skipUnitHref = (course: string, unit: string, exam?: string | null) => `${unitQuizHref(course, unit, exam)}&skip=1`;

/** The roadmap of an exam (module-wise when left out), at a unit. */
export function roadmapHref(course: string, exam?: string | null, unit?: string | null) {
  const params = new URLSearchParams();
  if (exam) params.set('exam', exam);
  if (unit) params.set('unit', unit);
  return `${courseHref(course)}/roadmap${params.size ? `?${params}` : ''}`;
}

export const roadmapQuery = (course: string) => ({
  queryKey: ['roadmap', course],
  queryFn: () => roadmapApi.get(course),
  staleTime: 30_000,
});

/** The module test: its cover, the booklet, and later the report card. */
export const moduleTestHref = (course: string, moduleNo: number) => `${courseHref(course)}/module-test/${moduleNo}`;

export const moduleTestQuery = (course: string, moduleNo: number) => ({
  queryKey: ['module-test', course, moduleNo],
  queryFn: () => moduleTestApi.get(course, moduleNo),
});

/** The module test of a course, for its faculty. */
export const testPaperHref = (course: string, moduleNo: number) => `/faculty/course/${encodeURIComponent(course)}/module-test/${moduleNo}`;
/** The scripts of a module test, for its faculty. */
export const scriptsQuery = (course: string, moduleNo: number) => ({
  queryKey: ['scripts', course, moduleNo],
  queryFn: () => moduleTestApi.scripts(course, moduleNo),
});

/** A student's script, for its faculty (#217). */
export const scriptHref = (course: string, moduleNo: number, script: string, question?: number) =>
  `${testPaperHref(course, moduleNo)}/scripts/${encodeURIComponent(script)}${question ? `#question-${question}` : ''}`;

export const revisionQuery = { queryKey: ['revision'], queryFn: () => revisionApi.overview(), staleTime: 0 };

/** Under 'revision', so what is practised refreshes the overview as well. */
export const moduleRevisionQuery = (course: string, moduleNo: number) => ({
  queryKey: ['revision', course, moduleNo],
  queryFn: () => revisionApi.module(course, moduleNo),
  staleTime: 0,
});

/** What went wrong in a module, or a page under it. */
export const revisionHref = (course: string, moduleNo: number, page?: 'practise' | 'notes') =>
  `/student/revision/${encodeURIComponent(course)}/${moduleNo}${page ? `/${page}` : ''}`;

export const moduleName = (m: { module_no: number; title: string }) => (m.module_no ? `Module ${m.module_no}: ${m.title}` : m.title);
