"use client";

import React, { useCallback, useEffect, useMemo, useState, useRef } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useSearchParams } from 'next/navigation';
import { Check, Trash2, X } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import Combobox from '@/app/components/Combobox';
import { StudyText } from '@/app/components/Markdown';
import Modal from '@/app/components/Modal';
import { useToast } from '@/app/components/ToastContext';
import { Button, ButtonLink, CoursePicker, Empty, Loading, Mark, Notice, PageHead, Stepper, Tag, ToggleChips } from '@/app/components/ui';
import { analyticsApi } from '@/lib/api/analytics';
import { quizApi, type SavedQuizSummary } from '@/lib/api/quiz';
import type { GeneratedQuiz, QuizQuestion, StructuredTopic } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { markerFor } from '@/lib/markers';
import { reviewQueueQuery, topicsQuery, useCourseChoice, useCourses } from '@/lib/queries';
import { refreshRewards, rewardsText } from '@/lib/rewards';
import { askHref, BLOOM_LEVELS, bloomName, duration, friendlyDate, MAX_TOPIC_LENGTH, topicOptions } from '@/lib/study';
import styles from './Quiz.module.css';

// Must match the backend limit (schemas.QuizRequest.count).
const MIN_QUESTIONS = 5;
const MAX_QUESTIONS = 20;

const ADAPTIVE_REASONS: Record<string, string> = {
  spaced_review_due: 'It’s due for review, before you forget it.',
  ready_next_topic: 'You’ve mastered what it builds on.',
  weakest_topic: 'It’s your weakest topic.',
  not_started: 'You haven’t started it yet.',
  maintain_lowest: 'A short round keeps it fresh.',
};

// Questions as the server sends them before an answer: no key, nothing answered yet.
const unanswered = (qs: QuizQuestion[]): QuizQuestion[] =>
  qs.map(({ correct_index: _key, explanation: _why, ...rest }) => ({ ...rest, user_answer_index: -1, is_correct: false }));

export default function QuizPage() {
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const searchParams = useSearchParams();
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
  // Course the running quiz belongs to: the builder's course can change while a quiz is generated.
  const [quizCourse, setQuizCourse] = useState('');
  const [quizBloomLevels, setQuizBloomLevels] = useState<number[]>([]);
  const [adaptiveReason, setAdaptiveReason] = useState<string | null>(null);
  const [adaptiveLoading, setAdaptiveLoading] = useState(false);
  const [answerPending, setAnswerPending] = useState(false);
  const [retakePending, setRetakePending] = useState(false);
  const [confirmExit, setConfirmExit] = useState(false);
  const [toDelete, setToDelete] = useState<SavedQuizSummary | null>(null);
  const [deleting, setDeleting] = useState(false);
  // Bumped whenever a quiz starts or is left, so a late answer or save reply can't touch the next one.
  const runRef = useRef(0);
  // Refs guard against double clicks firing twice before React re-renders.
  const busyRef = useRef(false);
  const savingRef = useRef(false);
  const generateAbortRef = useRef<AbortController | null>(null);
  const questionHeadingRef = useRef<HTMLHeadingElement>(null);
  const resultsHeadingRef = useRef<HTMLHeadingElement>(null);

  const coursesQuery = useCourses();
  const courses = coursesQuery.data ?? [];
  const [courseCode, selectCourse] = useCourseChoice(courses);
  const course = courses.find(c => c.course_code === courseCode);

  const { data: analyticsData } = useQuery({
    queryKey: ['analytics', courseCode],
    queryFn: ({ signal }) => analyticsApi.getMy(courseCode, signal),
    enabled: !!courseCode,
    staleTime: 30_000,
  });

  const { data: topicsRaw } = useQuery({ ...topicsQuery(courseCode), enabled: !!courseCode });
  const topics: StructuredTopic[] = useMemo(() => (Array.isArray(topicsRaw) ? topicsRaw : []), [topicsRaw]);
  const topicOpts = useMemo(() => topicOptions(topics), [topics]);

  // '' means "Any topic": the whole course.
  const selectedTopic = topicChoice && topicChoice.course === courseCode
    ? topicChoice.topic
    : (searchParams.get('course') === courseCode ? topicParam : '');

  const belowTarget = analyticsData?.bloom_mastery && Object.keys(analyticsData.bloom_mastery).length > 0
    ? BLOOM_LEVELS
        .filter(bl => (analyticsData.bloom_mastery![bl.value] ?? 0) < 0.7)
        .map(bl => bl.value)
    : [];
  // When every level is weak there is nothing to focus on.
  const weakBloomLevels = belowTarget.length < BLOOM_LEVELS.length ? belowTarget : [];
  const bloomTouched = !!bloomChoice && bloomChoice.course === courseCode;
  // Until the student picks levels themselves, suggest their weaker levels (topics carry no Bloom level, #105).
  const bloomLevels = bloomTouched ? bloomChoice!.levels : weakBloomLevels;
  const bloomHint = bloomTouched
    ? (bloomLevels.length ? null : 'Questions can be at any level.')
    : weakBloomLevels.length
      ? 'Picked for you: the levels you’re weaker at.'
      : 'Questions can be at any level. Pick some to focus on them.';

  // The backend needs a topic; "Any topic" quizzes on the whole course.
  const requestTopic = (selectedTopic.trim() || course?.course_name || courseCode).slice(0, MAX_TOPIC_LENGTH);

  const { data: review } = useQuery({ ...reviewQueueQuery(courseCode), enabled: !!courseCode });
  const suggestion = review?.recommended;

  const { data: savedQuizzes = [], isPending: historyPending, isError: historyFailed, refetch: refetchHistory, isFetching: historyFetching } = useQuery({
    queryKey: ['quiz-saved', courseCode],
    queryFn: () => quizApi.listSaved(courseCode),
    enabled: !!courseCode,
    staleTime: 30_000,
  });

  const inProgress = questions.length > 0 && !showResults;

  useEffect(() => {
    if (!inProgress) return;
    // Measured from the start: browsers slow intervals down in background tabs.
    const startedAt = Date.now();
    const tick = setInterval(() => setTimer(Math.floor((Date.now() - startedAt) / 1000)), 1000);
    return () => clearInterval(tick);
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

  // The button that opened the results is gone; take focus to the score.
  useEffect(() => {
    if (showResults) resultsHeadingRef.current?.focus();
  }, [showResults]);

  const startQuiz = (data: { quiz_id: string; topic: string; questions: QuizQuestion[] }, forCourse: string, levels: number[], reason: string | null) => {
    runRef.current++;
    setQuizCourse(forCourse);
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

  const startGenerated = (data: GeneratedQuiz, forCourse: string, levels: number[]) => {
    if (!data.questions?.length) {
      setError('No questions were generated. Try a different topic.');
      return;
    }
    startQuiz(data, forCourse, data.bloom_levels?.length ? data.bloom_levels : levels, data.adaptive ? (data.reason || null) : null);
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
      startGenerated(data, courseCode, bloomLevels);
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
      startGenerated(await quizApi.adaptive(courseCode, Math.min(count, 10), controller.signal), courseCode, []);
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
    const run = runRef.current;
    setSelectedOption(index);
    setAnswerPending(true);
    try {
      const res = await quizApi.answer(quizId, questionIndex, index);
      if (run !== runRef.current) return;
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
      if (run !== runRef.current) return;
      setSelectedOption(null);
      showToast(getErrorMessage(e, 'Could not check your answer. Please try again.'), 'error');
    } finally {
      if (run === runRef.current) setAnswerPending(false);
    }
  };

  const saveResults = async (finished: QuizQuestion[]) => {
    if (!quizId || saved || savingRef.current) return;
    savingRef.current = true;
    const run = runRef.current;
    setSaving(true);
    setSaveFailed(false);
    try {
      const res = await quizApi.save({
        course_code: quizCourse, topic: quizTopic, questions: finished, bloom_levels: quizBloomLevels,
        quiz_id: quizId, adaptive: !!adaptiveReason,
      });
      // The student may have left the results already: then only the lists and the toast matter.
      if (run === runRef.current) {
        // later retakes of these questions are graded against the saved copy
        if (res.id) setQuizId(res.id);
        // show the server's grading, not anything computed locally
        if (res.questions?.length === finished.length) setQuestions(res.questions);
        setSaved(true);
      }
      queryClient.invalidateQueries({ queryKey: ['quiz-saved', quizCourse] });
      void refreshRewards(queryClient);
      const earned = rewardsText(res.rewards);
      showToast(earned ? `Results saved. ${earned}.` : 'Results saved. Your progress has been updated.', 'success');
    } catch (e) {
      if (run === runRef.current) setSaveFailed(true);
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
      void saveResults(questions);
    }
  };

  // Same questions again as a new server-side attempt (quizId is the saved quiz after a save).
  const handlePracticeAgain = () => {
    if (!quizId || !saved) return;
    void beginRetake(quizId, quizCourse, quizTopic, quizBloomLevels);
  };

  const handleExitToBuilder = useCallback(() => {
    runRef.current++;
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

  // A retake is a fresh attempt the server creates from the saved quiz (answers lock on first
  // submission); the questions come back without the answer key.
  const beginRetake = async (savedId: string, forCourse: string, fallbackTopic: string, fallbackLevels: number[]) => {
    if (busyRef.current) return;
    busyRef.current = true;
    setRetakePending(true);
    try {
      const data = await quizApi.startRetake(savedId);
      if (!data.questions?.length) {
        showToast('This quiz has no questions to retake.', 'error');
        return;
      }
      startQuiz(
        { quiz_id: data.quiz_id, topic: data.topic || fallbackTopic, questions: data.questions },
        forCourse,
        data.bloom_levels?.length ? data.bloom_levels : fallbackLevels,
        null,
      );
    } catch (e) {
      showToast(getErrorMessage(e, 'Could not start a retake.'), 'error');
    } finally {
      busyRef.current = false;
      setRetakePending(false);
    }
  };

  const handleRetake = (sq: SavedQuizSummary) => {
    if (sq.question_count === 0) return;
    void beginRetake(sq.id, sq.course_code || courseCode, sq.topic, sq.bloom_levels || []);
  };

  const toggleBloom = (level: number) => {
    const next = bloomLevels.includes(level) ? bloomLevels.filter((l) => l !== level) : [...bloomLevels, level].sort((a, b) => a - b);
    setBloomChoice({ course: courseCode, levels: next });
  };

  const handleTopicChange = (value: string) => {
    setTopicChoice({ course: courseCode, topic: value });
  };

  const confirmDelete = async () => {
    if (!toDelete || deleting) return;
    setDeleting(true);
    try {
      await quizApi.deleteSaved(toDelete.id);
      queryClient.setQueryData<SavedQuizSummary[]>(['quiz-saved', courseCode], list => list?.filter(x => x.id !== toDelete.id));
      setToDelete(null);
      showToast('Quiz deleted', 'success');
    } catch (e) {
      showToast(getErrorMessage(e, 'Couldn’t delete this quiz.'), 'error');
    } finally {
      setDeleting(false);
    }
  };

  const correctCount = questions.filter((q) => q.is_correct).length;
  const scorePct = questions.length ? Math.round((correctCount / questions.length) * 100) : 0;

  const q = questions[currentIndex];
  const running = questions.length > 0 && !showResults && !!q;
  const isLast = currentIndex === questions.length - 1;
  const colour = markerFor(quizCourse || courseCode, courses.map(c => c.course_code));

  // A-F or 1-6 answers the question. Enter works through the focused Next button.
  const pickRef = useRef<(index: number) => void>(() => {});
  useEffect(() => { pickRef.current = i => { if (q && i < q.options.length) void handleSelectOption(i); }; });
  useEffect(() => {
    if (!inProgress) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.altKey || e.ctrlKey || e.metaKey || e.repeat || (e.target as HTMLElement).closest('[role="dialog"], input, textarea')) return;
      const i = /^[a-f]$/i.test(e.key) ? e.key.toLowerCase().charCodeAt(0) - 97 : /^[1-6]$/.test(e.key) ? Number(e.key) - 1 : -1;
      if (i >= 0) pickRef.current(i);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [inProgress]);

  return (
    <AppShell role="student" nav="quiz">
      {questions.length === 0 && (
        <>
          <PageHead title="Quiz">Multiple-choice questions written from your course notes, with an explanation after each one.</PageHead>

          {coursesQuery.isError ? (
            <Notice onRetry={() => coursesQuery.refetch()} retrying={coursesQuery.isFetching}>
              {getErrorMessage(coursesQuery.error, 'Couldn’t load your courses.')}
            </Notice>
          ) : coursesQuery.isSuccess && courses.length === 0 ? (
            <Empty title="You aren’t enrolled in any courses yet">Ask your administrator to enrol you, then you can take quizzes here.</Empty>
          ) : (
            <>
              <CoursePicker courses={courses} value={courseCode} onChange={selectCourse} />

              <div className={styles.columns}>
                <div className={styles.builder}>
                  {suggestion?.topic && (
                    <section className={styles.suggestion} aria-labelledby="suggestion-title">
                      <div>
                        <p className={styles.small}>Suggested for you</p>
                        <h2 id="suggestion-title" className={styles.suggestionTopic}>
                          <Mark value={suggestion.mastery} colour={colour}>{suggestion.topic}</Mark>
                        </h2>
                        <p>{ADAPTIVE_REASONS[suggestion.reason]}</p>
                      </div>
                      <Button variant="primary" busy={adaptiveLoading} disabled={loading || adaptiveLoading} onClick={handleAdaptive}>
                        {adaptiveLoading ? 'Writing questions…' : 'Start this quiz'}
                      </Button>
                    </section>
                  )}

                  <section className={styles.form} aria-labelledby="own-title">
                    <h2 id="own-title" className={styles.sectionTitle}>Make your own</h2>
                    <Combobox
                      id="quiz-topic"
                      label="Topic"
                      value={selectedTopic}
                      onChange={handleTopicChange}
                      options={topicOpts}
                      anyOptionLabel="Any topic (whole course)"
                      allowCustom
                      maxLength={MAX_TOPIC_LENGTH}
                      placeholder="Any topic, or type your own"
                      emptyMessage="No topics for this course yet. Type your own."
                      disabled={!courseCode}
                    />
                    <ToggleChips label="Difficulty (Bloom’s levels)" options={BLOOM_LEVELS} selected={bloomLevels} onToggle={toggleBloom} hint={bloomHint} />
                    <Stepper label="Questions" value={count} min={MIN_QUESTIONS} max={MAX_QUESTIONS} onChange={setCount} fewer="Fewer questions" more="More questions" />
                    <div className={styles.actions}>
                      <Button
                        variant={suggestion?.topic ? 'secondary' : 'primary'}
                        busy={loading}
                        disabled={loading || adaptiveLoading || !courseCode}
                        onClick={handleGenerate}
                      >
                        {loading ? 'Writing questions…' : 'Start quiz'}
                      </Button>
                      {(loading || adaptiveLoading) && <Button variant="quiet" onClick={cancelGenerate}>Cancel</Button>}
                      {(loading || adaptiveLoading) && <span className={styles.small} role="status">This can take up to a minute.</span>}
                    </div>
                    {error && <Notice>{error}</Notice>}
                  </section>
                </div>

                <section aria-labelledby="history-title">
                  <h2 id="history-title" className={styles.sectionTitle}>Past quizzes</h2>
                  {savedQuizzes.length > 0 ? (
                    <ul className={styles.history}>
                      {savedQuizzes.map(sq => {
                        const pct = sq.total ? Math.round((sq.score / sq.total) * 100) : 0;
                        return (
                          <li key={sq.id}>
                            <div className={styles.historyText}>
                              <p className={styles.historyTopic}><Mark value={pct / 100} colour={colour}>{sq.topic}</Mark></p>
                              <p className={styles.small}>{sq.score} of {sq.total} correct, {friendlyDate(sq.created_at).replace(/^[TY]/, c => c.toLowerCase())}</p>
                            </div>
                            <Button size="sm" onClick={() => handleRetake(sq)} disabled={retakePending || sq.question_count === 0} aria-label={`Retake ${sq.topic}`}>Retake</Button>
                            <button type="button" className={styles.iconBtn} onClick={() => setToDelete(sq)} aria-label={`Delete quiz ${sq.topic}`} title="Delete">
                              <Trash2 size={17} aria-hidden="true" />
                            </button>
                          </li>
                        );
                      })}
                    </ul>
                  ) : historyFailed ? (
                    <Notice onRetry={() => refetchHistory()} retrying={historyFetching}>Couldn’t load your past quizzes.</Notice>
                  ) : historyPending ? (
                    <Loading label="Loading past quizzes" lines={3} />
                  ) : (
                    <Empty>Finished quizzes are kept here with your score, ready to retake.</Empty>
                  )}
                </section>
              </div>
            </>
          )}
        </>
      )}

      {running && (
        <div className={styles.run}>
          <header>
            <div className={styles.runTop}>
              <p className={styles.runTopic}>{quizTopic}</p>
              <Button size="sm" variant="quiet" onClick={() => setConfirmExit(true)}>Exit quiz</Button>
            </div>
            <ol className={styles.ticks} aria-hidden="true">
              {questions.map((item, i) => (
                <li key={i} className={item.correct_index == null ? (i === currentIndex ? styles.tickNow : undefined) : item.is_correct ? styles.tickRight : styles.tickWrong}>
                  {item.correct_index != null && (item.is_correct ? <Check size={13} strokeWidth={3.5} /> : <X size={13} strokeWidth={3.5} />)}
                </li>
              ))}
            </ol>
            <p className={styles.runMeta}>
              <span>Question {currentIndex + 1} of {questions.length}</span>
              {bloomName(q.bloom_level) && <Tag title="Bloom’s level">{bloomName(q.bloom_level)}</Tag>}
              <span className={styles.clock}>{duration(timer)}</span>
            </p>
            {currentIndex === 0 && adaptiveReason && ADAPTIVE_REASONS[adaptiveReason] && <p className={styles.small}>{ADAPTIVE_REASONS[adaptiveReason]}</p>}
          </header>

          <h1 ref={questionHeadingRef} tabIndex={-1} className={styles.question}><StudyText text={q.question} /></h1>

          <div className={styles.options} role="group" aria-label="Answers">
            {q.options.map((opt, idx) => {
              const isSelected = selectedOption === idx;
              const right = answered && idx === q.correct_index;
              const wrong = answered && isSelected && !right;
              return (
                <button
                  key={idx}
                  type="button"
                  className={`${styles.option} ${right ? styles.right : wrong ? styles.wrong : isSelected ? styles.picked : ''}`}
                  aria-pressed={isSelected}
                  // aria-disabled keeps the answered options readable and focus where it was.
                  aria-disabled={answered || answerPending}
                  onClick={() => { if (!answered && !answerPending) void handleSelectOption(idx); }}
                >
                  <span className={styles.letter} aria-hidden="true">
                    {right ? <Check size={18} strokeWidth={3} /> : wrong ? <X size={18} strokeWidth={3} /> : String.fromCharCode(65 + idx)}
                  </span>
                  <span className={styles.optionText}>{right ? <Mark value={1} colour="green"><StudyText text={opt} /></Mark> : <StudyText text={opt} />}</span>
                  {(right || wrong || (isSelected && answerPending)) && (
                    <span className={styles.verdict}>
                      {right ? (isSelected ? 'Your answer, correct' : 'Correct answer') : wrong ? 'Your answer' : 'Checking…'}
                    </span>
                  )}
                </button>
              );
            })}
          </div>

          <div aria-live="polite">
            {answered ? (
              <div className={styles.feedback}>
                <div>
                  <p className={q.is_correct ? styles.yes : styles.no}>{q.is_correct ? 'Correct' : 'Not quite'}</p>
                  {q.explanation && <div className={styles.explanation}><StudyText text={q.explanation} /></div>}
                </div>
                <Button variant="primary" onClick={handleNext} autoFocus>{isLast ? 'See results' : 'Next question'}</Button>
              </div>
            ) : (
              <p className={styles.keys}>Press A to {String.fromCharCode(64 + q.options.length)} to answer.</p>
            )}
          </div>
        </div>
      )}

      {showResults && (
        <div className={styles.run}>
          <header>
            <h1 ref={resultsHeadingRef} tabIndex={-1} className={styles.score}>
              <Mark value={scorePct / 100} colour={colour}>{correctCount} of {questions.length} correct</Mark>
            </h1>
            <p className={styles.scoreText}>
              {quizTopic}, in {duration(timer)}.{' '}
              {scorePct >= 80 ? 'You know this well.' : scorePct >= 60 ? 'Nearly there. Look over the ones you missed.' : 'Read the explanations, ask the tutor, then try again.'}
            </p>
          </header>

          <div className={styles.actions}>
            <Button variant="primary" onClick={handlePracticeAgain} busy={retakePending} disabled={!saved || retakePending}>Retake this quiz</Button>
            <Button onClick={handleExitToBuilder}>New quiz</Button>
            {saving && <span className={styles.small} role="status">Saving your results…</span>}
          </div>
          {saveFailed && !saving && (
            <Notice onRetry={() => void saveResults(questions)}>Your results weren’t saved, so they don’t count towards your progress yet.</Notice>
          )}

          <ol className={styles.review} aria-label="Your answers">
            {questions.map((item, idx) => {
              const picked = item.user_answer_index != null && item.user_answer_index >= 0 ? item.options[item.user_answer_index] : undefined;
              const right = item.correct_index != null ? item.options[item.correct_index] : undefined;
              return (
                <li key={idx}>
                  <span className={item.is_correct ? styles.yes : styles.no}>
                    {item.is_correct ? <Check size={20} strokeWidth={3} aria-hidden="true" /> : <X size={20} strokeWidth={3} aria-hidden="true" />}
                    <span className="sr-only">{item.is_correct ? 'Correct' : 'Incorrect'}</span>
                  </span>
                  <div className={styles.reviewBody}>
                    <p className={styles.reviewQuestion}><StudyText text={item.question} /></p>
                    {!item.is_correct && (
                      <p className={styles.struck}><span className="sr-only">Your answer: </span>{picked !== undefined ? <s><StudyText text={picked} /></s> : 'Not answered'}</p>
                    )}
                    {right !== undefined && (
                      <p><span className="sr-only">Correct answer: </span><Mark value={1} colour="green"><StudyText text={right} /></Mark></p>
                    )}
                    {item.explanation && <div className={styles.explanation}><StudyText text={item.explanation} /></div>}
                    {!item.is_correct && (
                      <ButtonLink size="sm" variant="quiet" className={styles.askLink} href={askHref(quizCourse, `Help me understand this quiz question I got wrong: ${item.question}`)}>
                        Ask the tutor about this
                      </ButtonLink>
                    )}
                  </div>
                </li>
              );
            })}
          </ol>
        </div>
      )}

      <Modal
        isOpen={confirmExit}
        onClose={() => setConfirmExit(false)}
        title="Exit quiz?"
        footer={
          <>
            <Button onClick={() => setConfirmExit(false)}>Keep going</Button>
            <Button variant="danger" onClick={handleExitToBuilder}>Exit quiz</Button>
          </>
        }
      >
        <p>Your answers so far are recorded, but this quiz won’t be scored or added to your past quizzes.</p>
      </Modal>
      <Modal
        isOpen={!!toDelete}
        onClose={() => setToDelete(null)}
        title="Delete quiz?"
        busy={deleting}
        footer={
          <>
            <Button onClick={() => setToDelete(null)} disabled={deleting}>Cancel</Button>
            <Button variant="danger" onClick={confirmDelete} busy={deleting} disabled={deleting}>Delete</Button>
          </>
        }
      >
        <p>“{toDelete?.topic}” leaves your past quizzes for good. What you learned from it still counts.</p>
      </Modal>
    </AppShell>
  );
}
