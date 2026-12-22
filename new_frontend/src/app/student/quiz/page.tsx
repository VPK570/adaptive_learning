"use client";

import React, { useCallback, useEffect, useMemo, useState, useRef } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import axios from 'axios';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import Link from 'next/link';
import AppShell from '@/app/components/AppShell';
import Combobox from '@/app/components/Combobox';
import Modal from '@/app/components/Modal';
import ConfirmDialog, { DeleteIconButton } from '@/app/components/ConfirmDialog';
import { useOptimisticDelete } from '@/lib/useOptimisticDelete';
import QuizText from '@/app/components/QuizText';
import { quizApi, type SavedQuizSummary } from '@/lib/api/quiz';
import { coursesApi } from '@/lib/api/courses';
import { analyticsApi } from '@/lib/api/analytics';
import { Library, CheckCircle, SlidersHorizontal, BarChart3, Timer, Check, Lightbulb, ArrowRight, Trophy, X, LogOut, History } from 'lucide-react';
import type { GeneratedQuiz, QuizQuestion } from '@/lib/api/types';
import { curriculumTopicOptions, findTopicOption } from '@/lib/topics';
import { refreshRewards, resolveCourse, rewardsText } from '@/lib/rewards';
import { getErrorMessage } from '@/lib/errors';
import { useToast } from '@/app/components/ToastContext';
import styles from './Quiz.module.css';

const BLOOM_LEVELS = [
  { level: 1, label: 'Remember' },
  { level: 2, label: 'Understand' },
  { level: 3, label: 'Apply' },
  { level: 4, label: 'Analyze' },
  { level: 5, label: 'Evaluate' },
  { level: 6, label: 'Create' },
];

// Must match the backend limits (backend/app/validation.py MAX_TOPIC_LENGTH, schemas.QuizRequest.count).
const MAX_TOPIC_LENGTH = 100;
const MIN_QUESTIONS = 5;
const MAX_QUESTIONS = 20;
// Shared with the flashcards page so both open on the course the student last used.
const LAST_COURSE_KEY = 'student:lastCourse';

const ADAPTIVE_REASONS: Record<string, string> = {
  spaced_review_due: 'because it is due for review',
  ready_next_topic: 'because you have mastered its prerequisites',
  weakest_topic: 'because it is your weakest topic',
  not_started: 'because you have not started it yet',
  maintain_lowest: 'to keep your weakest topic fresh',
};

// Questions as the server sends them before an answer: no key, nothing answered yet.
const unanswered = (qs: QuizQuestion[]): QuizQuestion[] =>
  qs.map(({ correct_index: _key, explanation: _why, ...rest }) => ({ ...rest, user_answer_index: -1, is_correct: false }));

function formatLatency(ms: number | null): string {
  if (ms == null) return '–';
  const s = ms / 1000;
  if (s < 10) return `${s.toFixed(1)}s`;
  if (s < 60) return `${Math.round(s)}s`;
  return `${Math.floor(s / 60)}m ${String(Math.round(s % 60)).padStart(2, '0')}s`;
}

/** Mean time per answered question, from the times the server recorded. */
function averageLatency(qs: QuizQuestion[]): number | null {
  const times = qs
    .filter(q => (q.user_answer_index ?? -1) >= 0 && typeof q.latency_ms === 'number')
    .map(q => q.latency_ms as number);
  return times.length ? Math.round(times.reduce((a, b) => a + b, 0) / times.length) : null;
}

/** One history row per quiz: retakes are grouped under the attempt they started from (newest first). */
type QuizGroup = { key: string; latest: SavedQuizSummary; attempts: number; bestPct: number; best: SavedQuizSummary };

function groupHistory(rows: SavedQuizSummary[]): QuizGroup[] {
  const groups = new Map<string, QuizGroup>();
  for (const row of rows) {
    const key = row.root_id || row.id;
    const pct = row.total ? Math.round((row.score / row.total) * 100) : 0;
    const g = groups.get(key);
    if (!g) {
      groups.set(key, { key, latest: row, attempts: 1, bestPct: pct, best: row });
    } else {
      g.attempts += 1;
      if (pct > g.bestPct) { g.bestPct = pct; g.best = row; }
    }
  }
  return [...groups.values()];
}

const isTyping = (target: EventTarget | null) => {
  const el = target as HTMLElement | null;
  return !!el && (el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName));
};

function readLastCourse(): string {
  try { return typeof window !== 'undefined' ? window.localStorage.getItem(LAST_COURSE_KEY) || '' : ''; } catch { return ''; }
}

export default function QuizPage() {
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const courseParam = searchParams.get('course') || '';
  const topicParam = (searchParams.get('topic') || '').slice(0, MAX_TOPIC_LENGTH);
  // Set while a quiz runs, so a refresh can resume it.
  const quizParam = searchParams.get('quiz') || '';

  // Topic and Bloom choices belong to one course; switching course drops them.
  const [topicChoice, setTopicChoice] = useState<{ course: string; topic: string } | null>(null);
  const [bloomChoice, setBloomChoice] = useState<{ course: string; levels: number[] } | null>(null);
  const [count, setCount] = useState(10);
  const [questions, setQuestions] = useState<QuizQuestion[]>([]);
  const [currentIndex, setCurrentIndex] = useState(0);
  const [selectedOption, setSelectedOption] = useState<number | null>(null);
  const [answered, setAnswered] = useState(false);
  const [showResults, setShowResults] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [timer, setTimer] = useState(0);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [saveFailed, setSaveFailed] = useState(false);
  const [quizId, setQuizId] = useState<string | null>(null);
  // Course of the running quiz (a resumed quiz may belong to another course than the builder shows).
  const [quizCourse, setQuizCourse] = useState('');
  const [resuming, setResuming] = useState(false);
  // Topic and Bloom levels of the running quiz (may differ from the builder, e.g. adaptive picks).
  const [quizTopic, setQuizTopic] = useState('');
  const [quizBloomLevels, setQuizBloomLevels] = useState<number[]>([]);
  const [adaptiveReason, setAdaptiveReason] = useState<string | null>(null);
  const [adaptiveLoading, setAdaptiveLoading] = useState(false);
  const [answerPending, setAnswerPending] = useState(false);
  const [retakePending, setRetakePending] = useState(false);
  const [confirmExit, setConfirmExit] = useState(false);
  const timerRef = useRef<NodeJS.Timeout | null>(null);
  // Refs guard against double clicks firing twice before React re-renders.
  const busyRef = useRef(false);
  const savingRef = useRef(false);
  const generateAbortRef = useRef<AbortController | null>(null);
  const questionHeadingRef = useRef<HTMLHeadingElement>(null);
  // When the current question was shown, for the per-answer time sent to the server.
  const questionShownAtRef = useRef(0);
  const resumeTriedRef = useRef(false);

  const { data: courses = [], isLoading: coursesLoading } = useQuery({
    queryKey: ['courses'],
    queryFn: ({ signal }) => coursesApi.list(signal),
    staleTime: 30_000,
  });

  const courseCode = useMemo(
    () => resolveCourse(courseParam && courses.some(c => c.course_code === courseParam) ? courseParam : readLastCourse(), courses),
    [courses, courseParam],
  );
  const course = courses.find(c => c.course_code === courseCode);

  const selectCourse = (code: string) => {
    try { window.localStorage.setItem(LAST_COURSE_KEY, code); } catch { /* storage may be blocked */ }
    const params = new URLSearchParams(searchParams.toString());
    params.set('course', code);
    params.delete('topic');
    router.replace(`${pathname}?${params.toString()}`, { scroll: false });
  };

  const { data: analyticsData } = useQuery({
    queryKey: ['analytics', courseCode],
    queryFn: ({ signal }) => analyticsApi.getMy(courseCode, signal),
    enabled: !!courseCode,
    staleTime: 30_000,
  });

  // Topics of the approved curriculum, grouped by module; option values are topic ids (#166).
  const { data: curriculum } = useQuery({
    queryKey: ['curriculum', courseCode],
    queryFn: () => coursesApi.getCurriculum(courseCode),
    enabled: !!courseCode,
    staleTime: 30_000,
  });
  const topicOpts = useMemo(() => curriculumTopicOptions(curriculum), [curriculum]);

  // '' means "Any topic": the whole course. Otherwise a topic id, or free text (typed or a ?topic= name).
  const selectedTopic = topicChoice && topicChoice.course === courseCode
    ? topicChoice.topic
    : (courseParam === courseCode ? topicParam : '');
  const pickedTopic = findTopicOption(selectedTopic, topicOpts);

  const weakBloomLevels = analyticsData?.bloom_mastery && Object.keys(analyticsData.bloom_mastery).length > 0
    ? BLOOM_LEVELS
        .filter(bl => (analyticsData.bloom_mastery![bl.level] ?? 0) < 0.7)
        .map(bl => bl.level)
    : [];
  const bloomTouched = !!bloomChoice && bloomChoice.course === courseCode;
  // Until the student picks levels themselves, suggest their weaker levels (topics carry no Bloom level, #105).
  const bloomLevels = bloomTouched ? bloomChoice!.levels : weakBloomLevels;
  const bloomHint = bloomTouched
    ? (bloomLevels.length ? null : 'Any level: questions can be at any Bloom level.')
    : weakBloomLevels.length
      ? 'Pre-selected: the levels you are weaker at.'
      : 'Any level. Pick levels to focus on.';

  // The backend needs a topic; "Any topic" quizzes on the whole course.
  const requestTopic = (pickedTopic?.label || selectedTopic.trim() || course?.course_name || courseCode).slice(0, MAX_TOPIC_LENGTH);

  const { data: savedQuizzes = [] } = useQuery({
    queryKey: ['quiz-saved', courseCode],
    queryFn: () => quizApi.listSaved(courseCode),
    enabled: !!courseCode,
    staleTime: 30_000,
  });

  const [quizToDelete, setQuizToDelete] = useState<SavedQuizSummary | null>(null);
  const deleteQuiz = useOptimisticDelete<SavedQuizSummary>(
    ['quiz-saved', courseCode],
    quizApi.deleteSaved,
    { success: 'Quiz deleted from your history.', error: 'Could not delete this quiz.' },
  );
  const confirmDeleteQuiz = () => {
    if (!quizToDelete) return;
    const id = quizToDelete.id;
    setQuizToDelete(null);
    void deleteQuiz(id);
  };

  const inProgress = questions.length > 0 && !showResults;

  // The latest unsaved quiz of this course, offered for resuming in the builder.
  const { data: openQuiz } = useQuery({
    queryKey: ['quiz-open', courseCode],
    queryFn: () => quizApi.latestOpen(courseCode),
    enabled: !!courseCode && !inProgress && !showResults,
    staleTime: 10_000,
  });

  // The clock stops while an answer's explanation is on screen.
  const timerRunning = inProgress && !answered;
  useEffect(() => {
    if (timerRunning) {
      timerRef.current = setInterval(() => setTimer((t) => t + 1), 1000);
    }
    return () => {
      if (timerRef.current) clearInterval(timerRef.current);
    };
  }, [timerRunning]);

  // Warn before a refresh or tab close throws away a running quiz.
  useEffect(() => {
    if (!inProgress) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ''; };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [inProgress]);

  // Abort a pending generation if the student leaves the page.
  useEffect(() => () => generateAbortRef.current?.abort(), []);

  // Move focus to the new question so keyboard and screen reader users follow along,
  // and start timing it.
  useEffect(() => {
    if (!inProgress) return;
    questionShownAtRef.current = performance.now();
    questionHeadingRef.current?.focus();
  }, [currentIndex, inProgress]);

  // `meta` is passed when the quiz state set in the same event has not rendered yet (a resumed quiz).
  const saveResults = async (
    finished: QuizQuestion[],
    meta?: { id: string; course: string; topic: string; levels: number[]; adaptive: boolean },
  ) => {
    const id = meta?.id ?? quizId;
    const course = meta?.course ?? (quizCourse || courseCode);
    if (!id || (!meta && saved) || savingRef.current) return;
    savingRef.current = true;
    setSaving(true);
    setSaveFailed(false);
    try {
      const res = await quizApi.save({
        course_code: course, topic: meta?.topic ?? quizTopic, questions: finished,
        bloom_levels: meta?.levels ?? quizBloomLevels, quiz_id: id, adaptive: meta?.adaptive ?? !!adaptiveReason,
      });
      // later retakes of these questions are graded against the saved copy
      if (res.id) setQuizId(res.id);
      // show the server's grading, not anything computed locally
      if (res.questions?.length === finished.length) setQuestions(res.questions);
      setSaved(true);
      queryClient.invalidateQueries({ queryKey: ['quiz-saved', course] });
      queryClient.invalidateQueries({ queryKey: ['quiz-open', course] });
      queryClient.invalidateQueries({ queryKey: ['review-queue', course] });
      void refreshRewards(queryClient);
      const earned = rewardsText(res.rewards);
      showToast(earned ? `Results saved. ${earned}` : 'Results saved. Your progress has been updated.', 'success');
    } catch (e) {
      setSaveFailed(true);
      showToast(getErrorMessage(e, 'Failed to save your results.'), 'error');
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  };

  // ?quiz=<id> while a quiz runs; removed when it ends.
  const setQuizParam = (id: string | null, course?: string) => {
    const params = new URLSearchParams(window.location.search);
    if (id) params.set('quiz', id); else params.delete('quiz');
    if (course) params.set('course', course);
    const qs = params.toString();
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
  };

  const startQuiz = (
    data: { quiz_id?: string | null; topic: string; questions: QuizQuestion[] },
    levels: number[],
    reason: string | null,
    resume?: { course: string; questions: QuizQuestion[] },
  ) => {
    const qs = resume ? resume.questions : unanswered(data.questions);
    const next = resume ? qs.findIndex(item => (item.user_answer_index ?? -1) < 0) : 0;
    const course = resume?.course || courseCode;
    // Only a real id goes into state and the URL; without one a refresh cannot resume, so no ?quiz=.
    const id = typeof data.quiz_id === 'string' && data.quiz_id ? data.quiz_id : null;
    setQuizId(id);
    setQuizCourse(course);
    setQuestions(qs);
    setQuizTopic(data.topic);
    setQuizBloomLevels(levels);
    setAdaptiveReason(reason);
    setCurrentIndex(next < 0 ? Math.max(0, qs.length - 1) : next);
    setSelectedOption(null);
    setAnswered(false);
    setAnswerPending(false);
    setShowResults(false);
    setSaved(false);
    setSaveFailed(false);
    // A resumed quiz's clock continues from the time already spent on its answers.
    setTimer(resume ? Math.round(qs.reduce((sum, item) => sum + (item.latency_ms || 0), 0) / 1000) : 0);
    setQuizParam(resume && next < 0 ? null : id, course);
    if (resume && next < 0 && id) {
      // Every question was answered before the refresh: go straight to the results.
      setShowResults(true);
      void saveResults(qs, { id, course, topic: data.topic, levels, adaptive: !!reason });
    }
  };

  const startGenerated = (data: GeneratedQuiz, levels: number[]) => {
    if (!data.questions?.length) {
      setError('No questions were generated. Try a different topic.');
      return;
    }
    startQuiz(data, data.bloom_levels?.length ? data.bloom_levels : levels, data.adaptive ? (data.reason || null) : null);
  };

  const handleGenerate = async () => {
    if (busyRef.current || !courseCode) return;
    busyRef.current = true;
    setLoading(true);
    setError('');
    const controller = new AbortController();
    generateAbortRef.current = controller;
    try {
      const data = await quizApi.generate(
        {
          course_code: courseCode,
          topic: requestTopic,
          topic_id: pickedTopic?.value,
          count,
          bloom_levels: bloomLevels.length ? bloomLevels : undefined,
        },
        controller.signal,
      );
      startGenerated(data, bloomLevels);
    } catch (e) {
      if (!controller.signal.aborted) setError(getErrorMessage(e, 'Failed to generate the quiz. Please try again.'));
    } finally {
      busyRef.current = false;
      generateAbortRef.current = null;
      setLoading(false);
    }
  };

  // The learner model picks the topic and levels; the builder's own choices are left alone.
  const handleAdaptive = async () => {
    if (busyRef.current || !courseCode) return;
    busyRef.current = true;
    setAdaptiveLoading(true);
    setError('');
    const controller = new AbortController();
    generateAbortRef.current = controller;
    try {
      startGenerated(await quizApi.adaptive(courseCode, Math.min(count, 10), controller.signal), []);
    } catch (e) {
      if (!controller.signal.aborted) setError(getErrorMessage(e, 'Failed to generate a practice quiz. Please try again.'));
    } finally {
      busyRef.current = false;
      generateAbortRef.current = null;
      setAdaptiveLoading(false);
    }
  };

  const cancelGenerate = () => generateAbortRef.current?.abort();

  // Pick up a quiz left by a refresh: an unsaved first attempt continues where it stopped
  // (answers so far are locked server-side); a retake has nothing stored and restarts.
  const resumeQuiz = async (id: string) => {
    if (busyRef.current) return;
    busyRef.current = true;
    setResuming(true);
    try {
      if (id.startsWith('quiz:')) {
        const data = await quizApi.getSaved(id);
        if (!data.questions?.length) throw new Error('This quiz has no questions.');
        startQuiz({ quiz_id: data.quiz_id || id, topic: data.topic, questions: data.questions }, data.bloom_levels || [], null);
      } else {
        const data = await quizApi.getOpen(id);
        if (!data.questions?.length) throw new Error('This quiz has no questions.');
        try { window.localStorage.setItem(LAST_COURSE_KEY, data.course_code); } catch { /* storage may be blocked */ }
        startQuiz({ ...data, quiz_id: data.quiz_id || id }, data.bloom_levels || [], data.adaptive ? (data.reason || 'adaptive') : null,
          { course: data.course_code, questions: data.questions });
      }
    } catch (e) {
      setQuizParam(null);
      queryClient.invalidateQueries({ queryKey: ['quiz-open'] });
      // A 404 means the quiz was saved, discarded, or is past the resume window: back to the builder quietly.
      if (axios.isAxiosError(e) && e.response?.status === 404) {
        showToast('That quiz has expired or was already finished. Start a new one below.', 'info');
      } else {
        showToast(getErrorMessage(e, 'Could not resume that quiz. It may have been saved or discarded.'), 'error');
      }
    } finally {
      busyRef.current = false;
      setResuming(false);
    }
  };

  // A refresh mid-quiz lands here with ?quiz=<id>.
  useEffect(() => {
    if (!quizParam || resumeTriedRef.current) return;
    resumeTriedRef.current = true;
    void resumeQuiz(quizParam);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [quizParam]);

  const discardOpenQuiz = async (id: string) => {
    try {
      await quizApi.discardOpen(id);
    } catch (e) {
      showToast(getErrorMessage(e, 'Could not discard the quiz.'), 'error');
    } finally {
      queryClient.invalidateQueries({ queryKey: ['quiz-open', courseCode] });
    }
  };

  // The answer key never reaches the client before an answer: the server grades and reveals it.
  const handleSelectOption = async (index: number) => {
    if (answered || answerPending || !quizId) return;
    const questionIndex = currentIndex;
    const latency = Math.max(0, Math.round(performance.now() - questionShownAtRef.current));
    setSelectedOption(index);
    setAnswerPending(true);
    try {
      const res = await quizApi.answer(quizId, questionIndex, index, latency);
      setQuestions(prev => prev.map((item, i) => i === questionIndex ? {
        ...item,
        user_answer_index: res.user_answer_index,
        is_correct: res.is_correct,
        correct_index: res.correct_index,
        explanation: res.explanation,
        // sent with the save; the server keeps the time it recorded first
        latency_ms: latency,
      } : item));
      setSelectedOption(res.user_answer_index);
      setAnswered(true);
    } catch (e) {
      setSelectedOption(null);
      showToast(getErrorMessage(e, 'Could not check your answer. Please try again.'), 'error');
    } finally {
      setAnswerPending(false);
    }
  };

  const handleNext = () => {
    if (!answered) return;
    if (currentIndex < questions.length - 1) {
      setCurrentIndex((i) => i + 1);
      setSelectedOption(null);
      setAnswered(false);
    } else if (!showResults) {
      setShowResults(true);
      if (timerRef.current) clearInterval(timerRef.current);
      setQuizParam(null);
      void saveResults(questions);
    }
  };

  // Same questions again, graded against the saved copy (quizId is the saved quiz after a save).
  const handlePracticeAgain = () => {
    if (!quizId || !saved) return;
    startQuiz({ quiz_id: quizId, topic: quizTopic, questions }, quizBloomLevels, null);
  };

  const handleExitToBuilder = useCallback(() => {
    setConfirmExit(false);
    const params = new URLSearchParams(window.location.search);
    if (params.has('quiz')) {
      params.delete('quiz');
      const qs = params.toString();
      router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
    }
    // an unsaved quiz left now is offered for resuming in the builder
    queryClient.invalidateQueries({ queryKey: ['quiz-open'] });
    setQuestions([]);
    setQuizId(null);
    setAdaptiveReason(null);
    setShowResults(false);
    setCurrentIndex(0);
    setSelectedOption(null);
    setAnswered(false);
    setAnswerPending(false);
    setTimer(0);
  }, [router, pathname, queryClient]);

  // History rows carry no questions (they hold the answer key); load them from the server.
  const handleRetake = async (sq: SavedQuizSummary) => {
    if (busyRef.current || sq.question_count === 0) return;
    busyRef.current = true;
    setRetakePending(true);
    try {
      const data = await quizApi.getSaved(sq.id);
      if (!data.questions?.length) {
        showToast('This quiz has no questions to retake.', 'error');
        return;
      }
      startQuiz(
        { quiz_id: data.quiz_id || sq.id, topic: data.topic || sq.topic, questions: data.questions },
        data.bloom_levels?.length ? data.bloom_levels : (sq.bloom_levels || []),
        null,
      );
    } catch (e) {
      showToast(getErrorMessage(e, 'Could not start a retake.'), 'error');
    } finally {
      busyRef.current = false;
      setRetakePending(false);
    }
  };

  const toggleBloom = (level: number) => {
    const next = bloomLevels.includes(level) ? bloomLevels.filter((l) => l !== level) : [...bloomLevels, level].sort((a, b) => a - b);
    setBloomChoice({ course: courseCode, levels: next });
  };

  const handleTopicChange = (value: string) => {
    setTopicChoice({ course: courseCode, topic: value });
  };

  const formatTime = (s: number) => {
    const m = Math.floor(s / 60);
    const sec = s % 60;
    return `${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}`;
  };

  const correctCount = questions.filter((q) => q.is_correct).length;
  const scorePct = questions.length ? Math.round((correctCount / questions.length) * 100) : 0;

  const avgLatency = averageLatency(questions);
  const historyGroups = useMemo(() => groupHistory(savedQuizzes), [savedQuizzes]);

  const q = questions[currentIndex];

  // Keys 1-9 pick the matching option (not while typing or while a dialog is open).
  useEffect(() => {
    if (!inProgress || answered || answerPending || confirmExit || !q) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.altKey || e.ctrlKey || e.metaKey || e.repeat || isTyping(e.target)) return;
      const n = Number(e.key);
      if (!Number.isInteger(n) || n < 1 || n > q.options.length) return;
      e.preventDefault();
      void handleSelectOption(n - 1);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  const bloomLabel = q ? BLOOM_LEVELS.find(b => b.level === q.bloom_level)?.label : undefined;
  const optionLetter = (i: number) => String.fromCharCode(65 + i);

  return (
    <AppShell navRole="student" activeNavKey="quiz" topBarVariant="search">
      <div className={styles.container}>
        {questions.length === 0 && !showResults && (
          <>
            <section className={styles.headerSection}>
              <h1>AI Assessment Lab</h1>
              <p>Select a course to generate a specialized quiz tailored to your learning progress.</p>
            </section>

            {openQuiz && openQuiz.answered < openQuiz.total && (
              <div className={styles.glassCard} role="status" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 'var(--space-4)', marginBottom: 'var(--space-6)' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', minWidth: 0 }}>
                  <History size={20} style={{ color: 'var(--color-primary)', flexShrink: 0 }} aria-hidden="true" />
                  <p style={{ fontSize: 14, minWidth: 0, overflowWrap: 'anywhere' }}>
                    You have an unfinished quiz on <strong>{openQuiz.topic}</strong> ({openQuiz.answered} of {openQuiz.total} answered).
                  </p>
                </div>
                <div style={{ display: 'flex', gap: 'var(--space-3)' }}>
                  <button type="button" className={styles.ghostBtn} onClick={() => void discardOpenQuiz(openQuiz.quiz_id)} disabled={resuming}>
                    Discard
                  </button>
                  <button type="button" className={styles.primaryBtn} onClick={() => void resumeQuiz(openQuiz.quiz_id)} disabled={resuming || loading || adaptiveLoading}>
                    {resuming ? 'Resuming…' : 'Resume quiz'}
                  </button>
                </div>
              </div>
            )}

            <section className={styles.configGrid}>
              <div className={styles.glassCard}>
                <h3>
                  <Library size={20} style={{ color: 'var(--color-primary)' }} />
                  Select Knowledge Source
                </h3>
                {!coursesLoading && courses.length === 0 ? (
                  <p className={styles.emptyText}>
                    You aren&apos;t enrolled in any courses yet. <Link href="/student/dashboard">Go to your dashboard</Link>.
                  </p>
                ) : (
                  <div className={styles.courseGrid} role="radiogroup" aria-label="Course">
                    {courses.map((c) => (
                      <label key={c.course_code} className={`${styles.courseOption} ${courseCode === c.course_code ? styles.courseOptionActive : ''}`}>
                        <input type="radio" name="course" checked={courseCode === c.course_code} onChange={() => selectCourse(c.course_code)} />
                        <div>
                          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 'var(--space-2)' }}>
                            <span className={styles.courseCode}>{c.course_code}</span>
                            <CheckCircle size={20} className={styles.checkIcon} style={{ opacity: courseCode === c.course_code ? 1 : 0 }} aria-hidden="true" />
                          </div>
                          <p style={{ fontWeight: 600, fontSize: 14 }}>{c.course_name}</p>
                        </div>
                      </label>
                    ))}
                  </div>
                )}
                <div style={{ marginTop: 'var(--space-6)' }}>
                  <Combobox
                    id="quiz-topic"
                    label="Topic focus"
                    labelClassName={styles.fieldLabel}
                    value={pickedTopic?.value ?? selectedTopic}
                    onChange={handleTopicChange}
                    options={topicOpts}
                    anyOptionLabel="Any topic (whole course)"
                    allowCustom
                    maxLength={MAX_TOPIC_LENGTH}
                    placeholder="Any topic, or type your own"
                    emptyMessage="No approved curriculum yet. Type your own topic."
                    disabled={!courseCode}
                  />
                </div>
              </div>

              <div className={styles.glassCard} style={{ display: 'flex', flexDirection: 'column' }}>
                <h3>
                  <SlidersHorizontal size={20} style={{ color: 'var(--color-secondary)' }} />
                  Quiz Parameters
                </h3>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-6)', flex: 1 }}>
                  <div>
                    <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 'var(--space-2)' }}>
                      <label htmlFor="quiz-count" style={{ fontSize: 12, fontWeight: 600 }}>Question Count</label>
                      <span style={{ font: 'var(--text-mono-md)', color: 'var(--color-primary)' }} aria-hidden="true">{count}</span>
                    </div>
                    <input
                      id="quiz-count"
                      type="range" min={MIN_QUESTIONS} max={MAX_QUESTIONS} value={count}
                      onChange={(e) => setCount(Math.min(MAX_QUESTIONS, Math.max(MIN_QUESTIONS, Number(e.target.value))))}
                      style={{ width: '100%', accentColor: 'var(--color-primary)', height: 4, background: 'var(--color-surface-container-high)', borderRadius: 'var(--radius-md)', appearance: 'none', cursor: 'pointer' }}
                    />
                  </div>
                  <div role="group" aria-labelledby="quiz-bloom-label">
                    <p id="quiz-bloom-label" style={{ fontSize: 12, fontWeight: 600, marginBottom: 'var(--space-3)' }}>Bloom&apos;s Taxonomy Levels</p>
                    <div className={styles.bloomFilters}>
                      {BLOOM_LEVELS.map((bl) => {
                        const on = bloomLevels.includes(bl.level);
                        return (
                          <button
                            type="button"
                            key={bl.level}
                            aria-pressed={on}
                            className={`${styles.bloomPill} ${on ? styles.bloomPillActive : ''}`}
                            onClick={() => toggleBloom(bl.level)}
                          >
                            {on && <Check size={12} aria-hidden="true" />}
                            {bl.label}
                          </button>
                        );
                      })}
                    </div>
                    {bloomHint && <p className={styles.fieldHint}>{bloomHint}</p>}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={handleGenerate}
                  disabled={loading || adaptiveLoading || !courseCode}
                  className={styles.generateBtn}
                >
                  {loading ? 'Generating… this can take up to a minute' : 'Generate Session'}
                </button>
                <button
                  type="button"
                  onClick={handleAdaptive}
                  disabled={loading || adaptiveLoading || !courseCode}
                  title="Picks the topic and difficulty you need most: due reviews first, then the next topic you're ready for"
                  className={styles.outlineBtn}
                  style={{ width: '100%', marginTop: 'var(--space-3)', color: 'var(--color-primary)', borderColor: 'var(--color-primary)' }}
                >
                  {adaptiveLoading ? 'Choosing your next practice… this can take up to a minute' : 'Practice what I need next'}
                </button>
                {(loading || adaptiveLoading) && (
                  <button type="button" className={styles.linkBtn} onClick={cancelGenerate}>Cancel</button>
                )}
                <p className={styles.errorText} role="alert">{error}</p>
              </div>
            </section>

            {historyGroups.length > 0 && (
              <section>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-end', marginBottom: 'var(--space-6)' }}>
                  <div>
                    <h3 style={{ font: 'var(--text-headline-sm)' }}>Performance History</h3>
                    <p style={{ color: 'var(--color-on-surface-variant)', fontSize: 12, marginTop: 4 }}>Review your previously generated sessions and analyze weak points.</p>
                  </div>
                </div>
                <div className={styles.historyGrid}>
                  {historyGroups.map(({ key, latest: sq, attempts, bestPct, best }) => {
                    const sqPct = sq.total ? Math.round((sq.score / sq.total) * 100) : 0;
                    const canRetake = sq.question_count !== 0;
                    return (
                      <div key={key} className={styles.historyCard}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 'var(--space-4)' }}>
                          <div style={{ width: 40, height: 40, borderRadius: 'var(--radius-md)', background: 'var(--color-surface-container-high)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                            <BarChart3 size={20} style={{ color: 'var(--color-primary)' }} aria-hidden="true" />
                          </div>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                            <span className={sqPct >= 70 ? styles.badgeScore : styles.badgeError}>
                              {attempts > 1 ? 'LATEST' : 'SCORE'}: {sqPct}%
                            </span>
                            <DeleteIconButton
                              label={attempts > 1 ? `Delete latest attempt: ${sq.topic}` : `Delete quiz: ${sq.topic}`}
                              onClick={() => setQuizToDelete(sq)}
                            />
                          </div>
                        </div>
                        <h4 className={styles.historyTopic} title={sq.topic}>{sq.topic}</h4>
                        <p style={{ fontSize: 11, color: 'var(--color-on-surface-variant)', marginTop: 4 }}>
                          {sq.course_code} • {attempts > 1 ? 'Latest' : ''} {sq.score}/{sq.total} correct{sq.created_at ? ` • ${new Date(sq.created_at).toLocaleDateString()}` : ''}
                        </p>
                        {attempts > 1 && (
                          <p style={{ fontSize: 11, color: 'var(--color-on-surface-variant)', marginTop: 2 }}>
                            {attempts} attempts • Best {bestPct}% ({best.score}/{best.total})
                          </p>
                        )}
                        <button
                          type="button"
                          className={styles.retakeBtn}
                          onClick={() => handleRetake(sq)}
                          disabled={!canRetake || retakePending}
                        >
                          Retake Quiz
                        </button>
                      </div>
                    );
                  })}
                </div>
              </section>
            )}
          </>
        )}

        {inProgress && (
          <section className={styles.quizInterface}>
            {adaptiveReason && (
              <p style={{ fontSize: 13, color: 'var(--color-on-surface-variant)', marginBottom: 'var(--space-4)' }}>
                Picked for you: <strong>{quizTopic}</strong>, {ADAPTIVE_REASONS[adaptiveReason] || 'based on your progress'}.
              </p>
            )}
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 'var(--space-4)', marginBottom: 'var(--space-6)' }}>
              <div>
                <h3 ref={questionHeadingRef} tabIndex={-1} style={{ font: 'var(--text-headline-sm)', outline: 'none' }}>
                  Question {currentIndex + 1} of {questions.length}
                </h3>
                <div className={styles.progressBar} role="progressbar" aria-label="Quiz progress" aria-valuemin={0} aria-valuemax={questions.length} aria-valuenow={currentIndex + (answered ? 1 : 0)}>
                  <div style={{ width: `${((currentIndex + (answered ? 1 : 0)) / questions.length) * 100}%` }} />
                </div>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)' }}>
                <div className={styles.timer}>
                  <Timer size={14} style={{ color: 'var(--color-secondary)' }} aria-hidden="true" />
                  <span aria-label="Elapsed time">{formatTime(timer)}</span>
                </div>
                <button type="button" className={styles.exitBtn} onClick={() => setConfirmExit(true)}>
                  <LogOut size={16} aria-hidden="true" />
                  Exit
                </button>
              </div>
            </div>

            {q && (
              <div className={styles.questionCard}>
                {bloomLabel && (
                  <div className={styles.questionTags}>
                    <span style={{ background: 'color-mix(in srgb, var(--color-primary) 10%, transparent)', color: 'var(--color-primary)' }}>
                      Bloom: {bloomLabel}
                    </span>
                  </div>
                )}
                <QuizText className={styles.questionText}>{q.question}</QuizText>
                <div role="group" aria-label={`Answer options for question ${currentIndex + 1}`} style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
                  {q.options.map((opt, idx) => {
                    const isSelected = selectedOption === idx;
                    const isCorrectOpt = answered && idx === q.correct_index;
                    const isWrongPick = answered && isSelected && !isCorrectOpt;
                    const locked = answered || answerPending;
                    const stateClass = isCorrectOpt
                      ? styles.optionCorrect
                      : isWrongPick
                        ? styles.optionIncorrect
                        : isSelected
                          ? styles.optionSelected
                          : '';
                    return (
                      <button
                        type="button"
                        key={idx}
                        aria-disabled={locked}
                        aria-pressed={isSelected}
                        aria-keyshortcuts={idx < 9 ? String(idx + 1) : undefined}
                        className={`${styles.optionBtn} ${locked ? styles.optionLocked : ''} ${stateClass}`}
                        onClick={() => { if (!locked) void handleSelectOption(idx); }}
                      >
                        <span className={styles.optionText}>
                          <span className={styles.optionLetter} aria-hidden="true">{optionLetter(idx)}</span>
                          <QuizText inline>{opt}</QuizText>
                        </span>
                        <span className={styles.optionStatus}>
                          {isCorrectOpt && (
                            <span className={styles.optionStatusLabel}>{isSelected ? 'Your answer · Correct' : 'Correct answer'}</span>
                          )}
                          {isWrongPick && <span className={styles.optionStatusLabel}>Your answer</span>}
                          {isSelected && answerPending && <span className={styles.optionStatusLabel}>Checking…</span>}
                          <span className={`${styles.optionMark} ${isCorrectOpt ? styles.optionMarkCorrect : isWrongPick ? styles.optionMarkIncorrect : isSelected ? styles.optionMarkSelected : ''}`}>
                            {isCorrectOpt && <Check size={12} aria-hidden="true" />}
                            {isWrongPick && <X size={12} aria-hidden="true" />}
                            {isSelected && !answered && <span className={styles.optionDot} />}
                          </span>
                        </span>
                      </button>
                    );
                  })}
                </div>

                {!answered && q.options.length > 1 && (
                  <p className={styles.fieldHint} style={{ marginTop: 'var(--space-3)' }}>
                    Tip: press 1–{Math.min(q.options.length, 9)} to pick an answer.
                  </p>
                )}

                <div aria-live="polite">
                  {answered && (
                    <div className={styles.feedbackArea}>
                      <div style={{ display: 'flex', gap: 'var(--space-3)', alignItems: 'flex-start' }}>
                        <div className={q.is_correct ? styles.feedbackIconCorrect : styles.feedbackIconIncorrect}>
                          {q.is_correct ? <Lightbulb size={20} aria-hidden="true" /> : <X size={20} aria-hidden="true" />}
                        </div>
                        <div style={{ flex: 1 }}>
                          <p style={{ fontWeight: 600, fontSize: 14, color: q.is_correct ? 'var(--color-secondary)' : 'var(--color-error)' }}>
                            {q.is_correct ? 'Correct' : 'Not quite'}
                          </p>
                          {!q.is_correct && q.correct_index != null && q.options[q.correct_index] != null && (
                            <p className={styles.feedbackText}>Correct answer: <QuizText inline>{q.options[q.correct_index]}</QuizText></p>
                          )}
                          {q.explanation && <QuizText className={styles.feedbackText}>{q.explanation}</QuizText>}
                        </div>
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 'var(--space-4)' }}>
                        <button type="button" className={styles.nextBtn} onClick={handleNext} autoFocus>
                          {currentIndex < questions.length - 1 ? 'Next Question' : 'See Results'}
                          <ArrowRight size={18} aria-hidden="true" />
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              </div>
            )}
          </section>
        )}

        {showResults && (
          <section className={styles.resultsScreen}>
            <div style={{ textAlign: 'center' }}>
              <div style={{ display: 'flex', justifyContent: 'center', marginBottom: 'var(--space-6)' }}>
                <div className={styles.scoreCircle}>
                  {scorePct}%
                  <div style={{ position: 'absolute', top: -8, right: -8, background: 'var(--color-secondary)', color: 'var(--color-on-secondary)', padding: 6, borderRadius: 'var(--radius-full)' }}>
                    <Trophy size={16} aria-hidden="true" />
                  </div>
                </div>
              </div>
              <h2 style={{ font: 'var(--text-headline-lg)' }}>{scorePct >= 80 ? 'Excellent Mastery!' : scorePct >= 60 ? 'Good Effort!' : 'Keep Practicing!'}</h2>
              <p style={{ color: 'var(--color-on-surface-variant)', marginTop: 'var(--space-2)' }}>
                You answered {correctCount} of {questions.length} questions correctly.
              </p>
            </div>

            <div className={styles.resultStats} style={{ marginTop: 'var(--space-8)' }}>
              <div className={styles.glassCard} style={{ textAlign: 'center', borderBottom: '2px solid var(--color-primary)' }}>
                <p style={{ fontSize: 12, color: 'var(--color-on-surface-variant)', textTransform: 'uppercase', fontWeight: 600 }}>Total Time</p>
                <p style={{ fontSize: 24, fontWeight: 700, marginTop: 'var(--space-2)' }}>{formatTime(timer)}</p>
              </div>
              <div className={styles.glassCard} style={{ textAlign: 'center', borderBottom: '2px solid var(--color-secondary)' }}>
                <p style={{ fontSize: 12, color: 'var(--color-on-surface-variant)', textTransform: 'uppercase', fontWeight: 600 }}>Correct</p>
                <p style={{ fontSize: 24, fontWeight: 700, marginTop: 'var(--space-2)' }}>{correctCount}/{questions.length}</p>
              </div>
              <div className={styles.glassCard} style={{ textAlign: 'center', borderBottom: '2px solid var(--color-tertiary)' }}>
                <p style={{ fontSize: 12, color: 'var(--color-on-surface-variant)', textTransform: 'uppercase', fontWeight: 600 }}>Avg. Time per Question</p>
                <p style={{ fontSize: 24, fontWeight: 700, marginTop: 'var(--space-2)' }}>{formatLatency(avgLatency)}</p>
              </div>
            </div>

            <div className={styles.glassCard} style={{ marginTop: 'var(--space-8)', padding: 0, overflow: 'hidden' }}>
              <div style={{ padding: 'var(--space-4) var(--space-6)', background: 'var(--color-surface-container-low)', borderBottom: '1px solid var(--color-outline-variant)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <h4 style={{ fontWeight: 600 }}>Review Questions</h4>
              </div>
              <ol className={styles.reviewList}>
                {questions.map((item, idx) => {
                  const picked = item.user_answer_index != null && item.user_answer_index >= 0 ? item.options[item.user_answer_index] : undefined;
                  const right = item.correct_index != null ? item.options[item.correct_index] : undefined;
                  return (
                    <li key={idx} className={styles.reviewItem}>
                      <div className={`${styles.reviewDot} ${item.is_correct ? styles.reviewDotCorrect : styles.reviewDotIncorrect}`}>
                        {item.is_correct ? <Check size={14} aria-hidden="true" /> : <X size={14} aria-hidden="true" />}
                      </div>
                      <div style={{ minWidth: 0, flex: 1 }}>
                        <p style={{ fontSize: 14, fontWeight: 500, overflowWrap: 'anywhere' }}>
                          <span className={styles.srOnly}>{item.is_correct ? 'Correct. ' : 'Incorrect. '}</span>
                          {idx + 1}. <QuizText inline>{item.question}</QuizText>
                        </p>
                        <dl className={styles.reviewAnswers}>
                          <dt>Your answer</dt>
                          <dd className={item.is_correct ? styles.reviewRight : styles.reviewWrong}>{picked != null ? <QuizText inline>{picked}</QuizText> : 'Not answered'}</dd>
                          {!item.is_correct && right !== undefined && (
                            <>
                              <dt>Correct answer</dt>
                              <dd className={styles.reviewRight}><QuizText inline>{right}</QuizText></dd>
                            </>
                          )}
                        </dl>
                        {item.explanation && <QuizText className={styles.reviewExplanation}>{item.explanation}</QuizText>}
                      </div>
                    </li>
                  );
                })}
              </ol>
            </div>

            <div style={{ display: 'flex', justifyContent: 'center', flexWrap: 'wrap', gap: 'var(--space-4)', padding: 'var(--space-8) 0' }}>
              <button type="button" className={styles.ghostBtn} onClick={handleExitToBuilder}>
                Exit to Builder
              </button>
              <button type="button" className={styles.outlineBtn} onClick={handlePracticeAgain} disabled={!saved}>
                Retake This Quiz
              </button>
              {(saving || saveFailed) && (
                <button type="button" className={styles.primaryBtn} onClick={() => void saveResults(questions)} disabled={saving}>
                  {saving ? 'Saving…' : 'Retry Save'}
                </button>
              )}
            </div>
          </section>
        )}
      </div>

      <Modal
        isOpen={confirmExit}
        onClose={() => setConfirmExit(false)}
        title="Exit quiz?"
        footer={
          <>
            <button type="button" className={styles.outlineBtn} onClick={() => setConfirmExit(false)}>Keep going</button>
            <button type="button" className={styles.dangerBtn} onClick={handleExitToBuilder}>Exit quiz</button>
          </>
        }
      >
        <p>Your answers so far are kept. You can resume this quiz from the quiz page for the next 24 hours; it is scored and added to your history only when you finish it.</p>
      </Modal>

      <ConfirmDialog
        isOpen={!!quizToDelete}
        onClose={() => setQuizToDelete(null)}
        onConfirm={confirmDeleteQuiz}
        title="Delete quiz?"
      >
        <p>
          &ldquo;{quizToDelete?.topic}&rdquo; will be removed from your history and can&apos;t be retaken. Your
          answers still count toward your progress.
        </p>
      </ConfirmDialog>
    </AppShell>
  );
}
