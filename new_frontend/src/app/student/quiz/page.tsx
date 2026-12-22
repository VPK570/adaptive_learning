"use client";

import React, { useCallback, useEffect, useMemo, useState, useRef } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import Link from 'next/link';
import AppShell from '@/app/components/AppShell';
import Combobox, { type ComboboxOption } from '@/app/components/Combobox';
import Modal from '@/app/components/Modal';
import ConfirmDialog, { DeleteIconButton } from '@/app/components/ConfirmDialog';
import { useOptimisticDelete } from '@/lib/useOptimisticDelete';
import { quizApi, type SavedQuizSummary } from '@/lib/api/quiz';
import { coursesApi } from '@/lib/api/courses';
import { analyticsApi } from '@/lib/api/analytics';
import { Library, CheckCircle, SlidersHorizontal, BarChart3, Timer, Check, Lightbulb, ArrowRight, Trophy, X, LogOut } from 'lucide-react';
import type { GeneratedQuiz, QuizQuestion, StructuredTopic } from '@/lib/api/types';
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

function readLastCourse(): string {
  try { return typeof window !== 'undefined' ? window.localStorage.getItem(LAST_COURSE_KEY) || '' : ''; } catch { return ''; }
}

function topicOptions(topics: StructuredTopic[]): ComboboxOption[] {
  return [...topics]
    .sort((a, b) => (a.order_index ?? 0) - (b.order_index ?? 0))
    .map(t => ({
      value: t.topic_name,
      label: t.module_no != null ? `Module ${t.module_no}: ${t.topic_name}` : undefined,
      description: (t.subtopics || []).slice(0, 3).join(', ') || undefined,
    }));
}

export default function QuizPage() {
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const courseParam = searchParams.get('course') || '';
  const topicParam = (searchParams.get('topic') || '').slice(0, MAX_TOPIC_LENGTH);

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

  const { data: topicsRaw } = useQuery({
    queryKey: ['topics', courseCode],
    queryFn: () => coursesApi.getStructuredTopics(courseCode),
    enabled: !!courseCode,
    staleTime: 30_000,
  });
  const topics: StructuredTopic[] = useMemo(() => (Array.isArray(topicsRaw) ? topicsRaw : []), [topicsRaw]);
  const topicOpts = useMemo(() => topicOptions(topics), [topics]);

  // '' means "Any topic": the whole course.
  const selectedTopic = topicChoice && topicChoice.course === courseCode
    ? topicChoice.topic
    : (courseParam === courseCode ? topicParam : '');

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
  const requestTopic = (selectedTopic.trim() || course?.course_name || courseCode).slice(0, MAX_TOPIC_LENGTH);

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

  useEffect(() => {
    if (inProgress) {
      timerRef.current = setInterval(() => setTimer((t) => t + 1), 1000);
    }
    return () => {
      if (timerRef.current) clearInterval(timerRef.current);
    };
  }, [inProgress]);

  // Warn before a refresh or tab close throws away a running quiz.
  useEffect(() => {
    if (!inProgress) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ''; };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [inProgress]);

  // Abort a pending generation if the student leaves the page.
  useEffect(() => () => generateAbortRef.current?.abort(), []);

  // Move focus to the new question so keyboard and screen reader users follow along.
  useEffect(() => {
    if (inProgress) questionHeadingRef.current?.focus();
  }, [currentIndex, inProgress]);

  const startQuiz = (data: { quiz_id: string; topic: string; questions: QuizQuestion[] }, levels: number[], reason: string | null) => {
    setQuizId(data.quiz_id);
    setQuestions(unanswered(data.questions));
    setQuizTopic(data.topic);
    setQuizBloomLevels(levels);
    setAdaptiveReason(reason);
    setCurrentIndex(0);
    setSelectedOption(null);
    setAnswered(false);
    setAnswerPending(false);
    setShowResults(false);
    setSaved(false);
    setSaveFailed(false);
    setTimer(0);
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
        { course_code: courseCode, topic: requestTopic, count, bloom_levels: bloomLevels.length ? bloomLevels : undefined },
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

  // The answer key never reaches the client before an answer: the server grades and reveals it.
  const handleSelectOption = async (index: number) => {
    if (answered || answerPending || !quizId) return;
    const questionIndex = currentIndex;
    setSelectedOption(index);
    setAnswerPending(true);
    try {
      const res = await quizApi.answer(quizId, questionIndex, index);
      setQuestions(prev => prev.map((item, i) => i === questionIndex ? {
        ...item,
        user_answer_index: res.user_answer_index,
        is_correct: res.is_correct,
        correct_index: res.correct_index,
        explanation: res.explanation,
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

  const saveResults = async (finished: QuizQuestion[]) => {
    if (!quizId || saved || savingRef.current) return;
    savingRef.current = true;
    setSaving(true);
    setSaveFailed(false);
    try {
      const res = await quizApi.save({
        course_code: courseCode, topic: quizTopic, questions: finished, bloom_levels: quizBloomLevels,
        quiz_id: quizId, adaptive: !!adaptiveReason,
      });
      // later retakes of these questions are graded against the saved copy
      if (res.id) setQuizId(res.id);
      // show the server's grading, not anything computed locally
      if (res.questions?.length === finished.length) setQuestions(res.questions);
      setSaved(true);
      queryClient.invalidateQueries({ queryKey: ['quiz-saved', courseCode] });
      queryClient.invalidateQueries({ queryKey: ['review-queue', courseCode] });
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

  const handleNext = () => {
    if (!answered) return;
    if (currentIndex < questions.length - 1) {
      setCurrentIndex((i) => i + 1);
      setSelectedOption(null);
      setAnswered(false);
    } else if (!showResults) {
      setShowResults(true);
      if (timerRef.current) clearInterval(timerRef.current);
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
    setQuestions([]);
    setQuizId(null);
    setAdaptiveReason(null);
    setShowResults(false);
    setCurrentIndex(0);
    setSelectedOption(null);
    setAnswered(false);
    setAnswerPending(false);
    setTimer(0);
  }, []);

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

  const q = questions[currentIndex];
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
                    value={selectedTopic}
                    onChange={handleTopicChange}
                    options={topicOpts}
                    anyOptionLabel="Any topic (whole course)"
                    allowCustom
                    maxLength={MAX_TOPIC_LENGTH}
                    placeholder="Any topic, or type your own"
                    emptyMessage="No topics for this course yet. Type your own topic."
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

            {savedQuizzes.length > 0 && (
              <section>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-end', marginBottom: 'var(--space-6)' }}>
                  <div>
                    <h3 style={{ font: 'var(--text-headline-sm)' }}>Performance History</h3>
                    <p style={{ color: 'var(--color-on-surface-variant)', fontSize: 12, marginTop: 4 }}>Review your previously generated sessions and analyze weak points.</p>
                  </div>
                </div>
                <div className={styles.historyGrid}>
                  {savedQuizzes.map((sq) => {
                    const sqPct = sq.total ? Math.round((sq.score / sq.total) * 100) : 0;
                    const canRetake = sq.question_count !== 0;
                    return (
                      <div key={sq.id} className={styles.historyCard}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 'var(--space-4)' }}>
                          <div style={{ width: 40, height: 40, borderRadius: 'var(--radius-md)', background: 'var(--color-surface-container-high)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                            <BarChart3 size={20} style={{ color: 'var(--color-primary)' }} aria-hidden="true" />
                          </div>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                            <span className={sqPct >= 70 ? styles.badgeScore : styles.badgeError}>
                              SCORE: {sqPct}%
                            </span>
                            <DeleteIconButton label={`Delete quiz: ${sq.topic}`} onClick={() => setQuizToDelete(sq)} />
                          </div>
                        </div>
                        <h4 className={styles.historyTopic} title={sq.topic}>{sq.topic}</h4>
                        <p style={{ fontSize: 11, color: 'var(--color-on-surface-variant)', marginTop: 4 }}>
                          {sq.course_code} • {sq.score}/{sq.total} correct{sq.created_at ? ` • ${new Date(sq.created_at).toLocaleDateString()}` : ''}
                        </p>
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
                <h4 id="quiz-question" style={{ font: 'var(--text-headline-md)', marginBottom: 'var(--space-8)', lineHeight: 1.6, overflowWrap: 'anywhere' }}>{q.question}</h4>
                <div role="group" aria-labelledby="quiz-question" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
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
                        className={`${styles.optionBtn} ${locked ? styles.optionLocked : ''} ${stateClass}`}
                        onClick={() => { if (!locked) void handleSelectOption(idx); }}
                      >
                        <span className={styles.optionText}>
                          <span className={styles.optionLetter} aria-hidden="true">{optionLetter(idx)}</span>
                          <span>{opt}</span>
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
                            <p className={styles.feedbackText}>Correct answer: {q.options[q.correct_index]}</p>
                          )}
                          {q.explanation && <p className={styles.feedbackText}>{q.explanation}</p>}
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
                <p style={{ fontSize: 24, fontWeight: 700, marginTop: 'var(--space-2)' }}>{questions.length ? Math.round(timer / questions.length) : 0}s</p>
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
                          {idx + 1}. {item.question}
                        </p>
                        <dl className={styles.reviewAnswers}>
                          <dt>Your answer</dt>
                          <dd className={item.is_correct ? styles.reviewRight : styles.reviewWrong}>{picked ?? 'Not answered'}</dd>
                          {!item.is_correct && right !== undefined && (
                            <>
                              <dt>Correct answer</dt>
                              <dd className={styles.reviewRight}>{right}</dd>
                            </>
                          )}
                        </dl>
                        {item.explanation && <p className={styles.reviewExplanation}>{item.explanation}</p>}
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
        <p>Your answers so far are recorded, but this quiz won&apos;t be scored or added to your history.</p>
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
