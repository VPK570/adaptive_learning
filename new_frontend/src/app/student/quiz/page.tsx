"use client";

import React, { useCallback, useEffect, useMemo, useState, useRef } from 'react';
import axios from 'axios';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useRouter, useSearchParams } from 'next/navigation';
import { Check, Trash2, X } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import Combobox from '@/app/components/Combobox';
import { StudyText } from '@/app/components/Markdown';
import Modal from '@/app/components/Modal';
import ReportItem from '@/app/components/ReportItem';
import SourceLink, { isReturning } from '@/app/components/SourceLink';
import StepReward from '@/app/components/StepReward';
import { useToast } from '@/app/components/ToastContext';
import { Button, ButtonLink, CoursePicker, Empty, Loading, Mark, Notice, PageHead, Stepper, Tag, ToggleChips } from '@/app/components/ui';
import { analyticsApi } from '@/lib/api/analytics';
import { quizApi, type SavedQuizSummary } from '@/lib/api/quiz';
import { roadmapApi } from '@/lib/api/roadmap';
import type { GeneratedQuiz, QuizQuestion, SkipResult, StepReward as Reward } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { markerFor } from '@/lib/markers';
import { curriculumQuery, reviewQueueQuery, roadmapHref, roadmapQuery, setUrlParams, unitCardsHref, unitHref, unitQuizHref, useCourseChoice, useCourses } from '@/lib/queries';
import { refreshRewards, rewardsText } from '@/lib/rewards';
import { askHref, BLOOM_LEVELS, bloomName, DIFFICULTIES, difficultyName, duration, friendlyDate, MAX_TOPIC_LENGTH } from '@/lib/study';
import { curriculumTopicOptions, findTopicOption } from '@/lib/topics';
import { useStudyTime } from '@/lib/useStudyTime';
import SkipSlip from './SkipSlip';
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

/** Mean seconds per answered question, from the times the server recorded. */
function averageSeconds(qs: QuizQuestion[]): number | null {
  const times = qs.filter(q => (q.user_answer_index ?? -1) >= 0).map(q => q.latency_ms).filter(ms => typeof ms === 'number');
  return times.length ? Math.round(times.reduce((a, b) => a + b, 0) / times.length / 1000) : null;
}

const percent = (q: SavedQuizSummary) => (q.total ? Math.round((q.score / q.total) * 100) : 0);

type QuizHistory = { latest: SavedQuizSummary; attempts: number; best: number };

/** One row per quiz: retakes are grouped under the attempt they started from (rows come newest first). */
function groupHistory(rows: SavedQuizSummary[]): QuizHistory[] {
  const groups = new Map<string, QuizHistory>();
  for (const row of rows) {
    const key = row.root_id || row.id;
    const group = groups.get(key);
    if (!group) groups.set(key, { latest: row, attempts: 1, best: percent(row) });
    else {
      group.attempts += 1;
      group.best = Math.max(group.best, percent(row));
    }
  }
  return [...groups.values()];
}

export default function QuizPage() {
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const searchParams = useSearchParams();
  const router = useRouter();
  // ?unit= is the quiz of a roadmap unit (#206): its questions are ready-made, and it goes back to the roadmap.
  const unitId = searchParams.get('unit');
  const roadmap = unitId ? roadmapHref(searchParams.get('course') ?? '', searchParams.get('exam'), unitId) : null;
  // &skip=1 is "I already know this" (#207): the quiz that can skip that unit. It is explained before it starts.
  const skipping = !!unitId && searchParams.get('skip') === '1';
  const roadmapData = useQuery({ ...roadmapQuery(searchParams.get('course') ?? ''), enabled: skipping });
  const skipUnit = skipping ? roadmapData.data?.modules.flatMap(m => m.units).find(u => u.id === unitId) : undefined;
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
  // ?quiz= is there while a quiz runs, so after a refresh it names the one to pick up.
  const [interruptedId] = useState(() => searchParams.get('quiz') || '');
  // ?result= is there while results are shown, so that a refresh or a look at the notes comes back to them.
  const [resultId] = useState(() => searchParams.get('result') || '');
  const [resuming, setResuming] = useState(!!interruptedId || !!resultId);
  const [skipResult, setSkipResult] = useState<SkipResult | null>(null);
  const [stepReward, setStepReward] = useState<Reward | null>(null);
  /** These results have just come in, as opposed to being opened again. */
  const [fresh, setFresh] = useState(false);
  const [starting, setStarting] = useState(false);
  /** Why the quiz of a unit can't be shown: it isn't made yet, or an error. */
  const [unitProblem, setUnitProblem] = useState<{ status?: 'making' | 'failed'; error?: string; gone?: boolean } | null>(null);
  const [discarding, setDiscarding] = useState(false);
  const [toDelete, setToDelete] = useState<SavedQuizSummary | null>(null);
  const [deleting, setDeleting] = useState(false);
  // Bumped whenever a quiz starts or is left, so a late answer or save reply can't touch the next one.
  const runRef = useRef(0);
  // Refs guard against double clicks firing twice before React re-renders.
  const busyRef = useRef(false);
  const savingRef = useRef(false);
  const generateAbortRef = useRef<AbortController | null>(null);
  const questionHeadingRef = useRef<HTMLHeadingElement>(null);
  /** Time spent so far, without the time explanations were on screen. */
  const elapsedRef = useRef(0);
  /** When the current question was shown, for the per-answer time sent to the server. */
  const shownAtRef = useRef(0);
  const resumeTriedRef = useRef(false);
  const resultsHeadingRef = useRef<HTMLHeadingElement>(null);
  const returningRef = useRef(isReturning(searchParams));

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

  const { data: curriculum } = useQuery({ ...curriculumQuery(courseCode), enabled: !!courseCode });
  const topicOpts = useMemo(() => curriculumTopicOptions(curriculum), [curriculum]);

  // '' means "Any topic": the whole course. Otherwise a topic id, or free text (typed or a ?topic= name).
  const selectedTopic = topicChoice && topicChoice.course === courseCode
    ? topicChoice.topic
    : (searchParams.get('course') === courseCode ? topicParam : '');
  const pickedTopic = findTopicOption(selectedTopic, topicOpts);

  const belowTarget = analyticsData?.bloom_mastery && Object.keys(analyticsData.bloom_mastery).length > 0
    ? BLOOM_LEVELS
        .filter(bl => (analyticsData.bloom_mastery![bl.value] ?? 0) < 0.7)
        .map(bl => bl.value)
    : [];
  // When every level is weak there is nothing to focus on.
  const weakBloomLevels = belowTarget.length < BLOOM_LEVELS.length ? belowTarget : [];
  const bloomTouched = !!bloomChoice && bloomChoice.course === courseCode;
  // A study plan link names the levels to practise.
  const linkedLevels = searchParams.get('course') === courseCode
    ? BLOOM_LEVELS.map(bl => bl.value).filter(v => searchParams.getAll('level').includes(String(v)))
    : [];
  const suggestedLevels = linkedLevels.length ? linkedLevels : weakBloomLevels;
  // Until the student picks levels themselves, suggest their weaker levels (topics carry no Bloom level, #105).
  const bloomLevels = bloomTouched ? bloomChoice!.levels : suggestedLevels;
  const bloomHint = bloomTouched
    ? (bloomLevels.length ? null : 'Questions can be at any level.')
    : linkedLevels.length
      ? 'Picked for you: the levels to practise next.'
      : weakBloomLevels.length
        ? 'Picked for you: the levels you’re weaker at.'
        : 'Questions can be at any level. Pick some to focus on them.';

  // The backend needs a topic; "Any topic" quizzes on the whole course.
  const requestTopic = (pickedTopic?.label || selectedTopic.trim() || course?.course_name || courseCode).slice(0, MAX_TOPIC_LENGTH);

  const { data: review } = useQuery({ ...reviewQueueQuery(courseCode), enabled: !!courseCode });
  const suggestion = review?.recommended;

  const { data: savedQuizzes = [], isPending: historyPending, isError: historyFailed, refetch: refetchHistory, isFetching: historyFetching } = useQuery({
    queryKey: ['quiz-saved', courseCode],
    queryFn: () => quizApi.listSaved(courseCode),
    enabled: !!courseCode,
    staleTime: 30_000,
  });

  const history = useMemo(() => groupHistory(savedQuizzes), [savedQuizzes]);

  // The results count too: that is where the explanations are.
  useStudyTime(questions.length > 0 ? quizCourse : null, 'quiz');

  const inProgress = questions.length > 0 && !showResults;
  // The clock stops while an explanation is being read.
  const clockRunning = inProgress && !answered;

  // The latest unfinished quiz of this course, offered for picking up again.
  const { data: openQuiz } = useQuery({
    queryKey: ['quiz-open', courseCode],
    queryFn: () => quizApi.latestOpen(courseCode),
    enabled: !!courseCode && !unitId && questions.length === 0,
    staleTime: 10_000,
  });

  useEffect(() => {
    if (!clockRunning) return;
    // Measured from the start: browsers slow intervals down in background tabs.
    const startedAt = Date.now() - elapsedRef.current;
    const read = () => {
      elapsedRef.current = Date.now() - startedAt;
      setTimer(Math.floor(elapsedRef.current / 1000));
    };
    const tick = setInterval(read, 1000);
    return () => { clearInterval(tick); elapsedRef.current = Date.now() - startedAt; };
  }, [clockRunning]);

  // Warn before a refresh or tab close interrupts a running quiz.
  useEffect(() => {
    if (!inProgress) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ''; };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [inProgress]);

  // Abort a pending generation if the student leaves the page.
  useEffect(() => () => generateAbortRef.current?.abort(), []);

  // Move focus to the new question so keyboard and screen reader users follow along, and start timing it.
  useEffect(() => {
    shownAtRef.current = performance.now();
    if (inProgress) questionHeadingRef.current?.focus();
  }, [currentIndex, inProgress]);

  // The button that opened the results is gone; take focus to the score.
  useEffect(() => {
    if (!showResults) return;
    if (!returningRef.current) resultsHeadingRef.current?.focus();
    returningRef.current = false;
  }, [showResults, skipResult]);   // the verdict on a skipped unit comes with a heading of its own

  /** `answered` keeps the answers of a quiz being picked up again; otherwise every question starts blank. */
  const startQuiz = (
    data: { quiz_id: string; topic: string; questions: QuizQuestion[] },
    forCourse: string, levels: number[], reason: string | null, resumed = false,
  ) => {
    const list = resumed ? data.questions : unanswered(data.questions);
    const next = resumed ? list.findIndex(item => (item.user_answer_index ?? -1) < 0) : 0;
    elapsedRef.current = resumed ? list.reduce((sum, item) => sum + (item.latency_ms || 0), 0) : 0;
    runRef.current++;
    setQuizCourse(forCourse);
    setQuizId(data.quiz_id);
    setQuestions(list);
    setQuizTopic(data.topic);
    setQuizBloomLevels(levels);
    setAdaptiveReason(reason);
    setCurrentIndex(Math.max(0, next));
    setSelectedOption(null);
    setAnswered(false);
    setAnswerPending(false);
    setShowResults(false);
    setSaved(false);
    setSaveFailed(false);
    setSkipResult(null);
    setStepReward(null);
    setTimer(Math.floor(elapsedRef.current / 1000));
    setUrlParams({ quiz: data.quiz_id, result: null });
    if (next < 0) {
      // Every question was already answered: go straight to the results.
      setShowResults(true);
      void saveResults(list, { id: data.quiz_id, course: forCourse, topic: data.topic, levels, adaptive: !!reason });
    }
  };

  const startGenerated = (data: GeneratedQuiz, forCourse: string, levels: number[]) => {
    if (!data.questions?.length) {
      setError('No questions were generated. Try a different topic.');
      return;
    }
    // Answers are checked against the server's copy, so a quiz it couldn't store can't be taken.
    if (!data.quiz_id) {
      setError('The quiz couldn’t be started. Please try again.');
      return;
    }
    startQuiz({ ...data, quiz_id: data.quiz_id }, forCourse, data.bloom_levels?.length ? data.bloom_levels : levels, data.adaptive ? (data.reason || null) : null);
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
        { course_code: courseCode, topic: requestTopic, topic_id: pickedTopic?.value, count, bloom_levels: bloomLevels.length ? bloomLevels : undefined },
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
  const reopenRef = useRef<() => void>(() => {});
  const handleSelectOption = async (index: number) => {
    if (answered || answerPending || !quizId) return;
    const questionIndex = currentIndex;
    const run = runRef.current;
    const latency = Math.max(0, Math.round(performance.now() - shownAtRef.current));
    setSelectedOption(index);
    setAnswerPending(true);
    try {
      const res = await quizApi.answer(quizId, questions[questionIndex].q_index ?? questionIndex, index, latency, questions[questionIndex].rev);
      if (run !== runRef.current) return;
      setQuestions(prev => prev.map((item, i) => i === questionIndex ? {
        ...item,
        user_answer_index: res.user_answer_index,
        is_correct: res.is_correct,
        correct_index: res.correct_index,
        explanation: res.explanation,
        latency_ms: latency,
      } : item));
      setSelectedOption(res.user_answer_index);
      setAnswered(true);
    } catch (e) {
      if (run !== runRef.current) return;
      setSelectedOption(null);
      // Faculty corrected this question or took it out: go on with the quiz as it is now.
      const changed = axios.isAxiosError(e) && e.response?.status === 409;
      showToast(getErrorMessage(e, 'Could not check your answer. Please try again.'), changed ? 'info' : 'error');
      if (changed) reopenRef.current();
    } finally {
      if (run === runRef.current) setAnswerPending(false);
    }
  };

  type Run = { id: string; course: string; topic: string; levels: number[]; adaptive: boolean };

  /** `started` is passed when the quiz was set up in the same event and its state has not rendered yet. */
  const saveResults = async (finished: QuizQuestion[], started?: Run) => {
    if ((!started && (!quizId || saved)) || savingRef.current) return;
    const { id, course: forCourse, topic, levels, adaptive } = started
      ?? { id: quizId!, course: quizCourse, topic: quizTopic, levels: quizBloomLevels, adaptive: !!adaptiveReason };
    savingRef.current = true;
    const run = runRef.current;
    setSaving(true);
    setSaveFailed(false);
    try {
      const res = await quizApi.save({
        course_code: forCourse, topic, questions: finished, bloom_levels: levels, quiz_id: id, adaptive,
      });
      // The student may have left the results already: then only the lists and the toast matter.
      if (run === runRef.current) {
        // later retakes of these questions are graded against the saved copy
        if (res.id) setQuizId(res.id);
        // show the server's grading, not anything computed locally
        if (res.questions?.length) setQuestions(res.questions);
        setSkipResult(res.skip ?? null);
        setStepReward(res.step_reward ?? null);
        setFresh(true);
        setSaved(true);
        setUrlParams({ quiz: null, result: res.id });
      }
      queryClient.invalidateQueries({ queryKey: ['quiz-saved', forCourse] });
      queryClient.invalidateQueries({ queryKey: ['quiz-open', forCourse] });
      if (unitId) void queryClient.invalidateQueries({ queryKey: roadmapQuery(forCourse).queryKey });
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
    if (roadmap) return router.push(roadmap);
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
    setUrlParams({ quiz: null, result: null });
    // An unfinished quiz left now is offered again.
    queryClient.invalidateQueries({ queryKey: ['quiz-open'] });
  }, [queryClient, roadmap, router]);

  // Pick up an unfinished quiz where it stopped; the server kept the answers so far.
  const resumeQuiz = async (id: string) => {
    if (busyRef.current) return;
    busyRef.current = true;
    setResuming(true);
    try {
      const data = await quizApi.getOpen(id);
      if (!data.questions?.length) throw new Error('This quiz has no questions.');
      selectCourse(data.course_code);
      startQuiz(data, data.course_code, data.bloom_levels || [], data.adaptive ? (data.reason || 'adaptive') : null, true);
    } catch (e) {
      setUrlParams({ quiz: null });
      queryClient.invalidateQueries({ queryKey: ['quiz-open'] });
      if (axios.isAxiosError(e) && e.response?.status === 404) {
        showToast('That quiz is already finished or too old to continue.', 'info');
      } else {
        showToast(getErrorMessage(e, 'Couldn’t continue that quiz.'), 'error');
      }
    } finally {
      busyRef.current = false;
      setResuming(false);
    }
  };

  /** Results that were shown before. */
  const openResult = () => quizApi.getResult(resultId).then(data => {
    runRef.current++;
    if (!unitId) selectCourse(data.course_code);
    setQuizCourse(data.course_code);
    setQuizId(data.id);
    setQuestions(data.questions);
    setQuizTopic(data.topic);
    setQuizBloomLevels(data.bloom_levels);
    setSkipResult(data.skip ?? null);
    setTimer(Math.floor(data.questions.reduce((sum, item) => sum + (item.latency_ms || 0), 0) / 1000));
    setSaved(true);
    setShowResults(true);
  }).catch(e => {
    const gone = axios.isAxiosError(e) && e.response?.status === 404;
    const message = gone ? 'These results were deleted.' : getErrorMessage(e, 'Couldn’t open the results.');
    if (unitId) return setUnitProblem({ error: message, gone });
    setUrlParams({ result: null });
    showToast(message, 'error');
  }).finally(() => setResuming(false));

  /** The quiz of the unit: the server picks up the one left open, or starts another. */
  const openUnitQuiz = () => {
    const forCourse = searchParams.get('course') ?? '';
    return roadmapApi.startQuiz(forCourse, unitId!, skipping).then(data => {
      // The try is used up from here on.
      if (skipping) void queryClient.invalidateQueries({ queryKey: roadmapQuery(forCourse).queryKey });
      if (data.status === 'ready') startQuiz(data, forCourse, [], null, true);
      else setUnitProblem({ status: data.status });
    }).catch(e => setUnitProblem({ error: getErrorMessage(e, 'Couldn’t open the quiz.') })).finally(() => setStarting(false));
  };
  const openAgain = () => {
    setUnitProblem(null);
    setStarting(!resultId);
    void (resultId ? openResult() : openUnitQuiz());
  };
  useEffect(() => {
    if ((!unitId && !resultId) || resumeTriedRef.current) return;
    resumeTriedRef.current = true;
    if (resultId) void openResult();
    else if (!skipping) void openUnitQuiz();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [unitId, resultId]);

  // A refresh in the middle of a quiz lands here with ?quiz=.
  useEffect(() => {
    if (unitId || !interruptedId || resumeTriedRef.current) return;
    resumeTriedRef.current = true;
    void resumeQuiz(interruptedId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [interruptedId, unitId]);

  const discardOpenQuiz = async (id: string) => {
    setDiscarding(true);
    try {
      await quizApi.discardOpen(id);
    } catch (e) {
      if (!(axios.isAxiosError(e) && e.response?.status === 404)) showToast(getErrorMessage(e, 'Couldn’t discard the quiz.'), 'error');
    } finally {
      await queryClient.invalidateQueries({ queryKey: ['quiz-open'] });
      setDiscarding(false);
    }
  };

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

  const averageTime = averageSeconds(questions);
  const correctCount = questions.filter((q) => q.is_correct).length;
  // Score per kind of question, when the quiz mixed them.
  const kinds = unitId ? DIFFICULTIES : BLOOM_LEVELS.map(b => ({ label: b.label, levels: [b.value] }));
  const byLevel = kinds.map(b => {
    const own = questions.filter(item => b.levels.includes(item.bloom_level ?? 0));
    return { label: b.label, total: own.length, right: own.filter(item => item.is_correct).length };
  }).filter(b => b.total > 0);
  const scorePct = questions.length ? Math.round((correctCount / questions.length) * 100) : 0;

  /** What a student who didn't get to skip the unit does next. */
  const studyHref = skipUnit?.steps.read === 'done' ? unitCardsHref : unitHref;
  const studyLabel = skipUnit?.steps.read === 'done' ? 'Go to the flashcards' : 'Start reading';
  const exam = searchParams.get('exam');

  const q = questions[currentIndex];
  const running = questions.length > 0 && !showResults && !!q;
  const isLast = currentIndex === questions.length - 1;
  const colour = markerFor(quizCourse || courseCode, courses.map(c => c.course_code));

  // A-F or 1-6 answers the question. Enter works through the focused Next button.
  const pickRef = useRef<(index: number) => void>(() => {});
  // The running quiz once more from the server, at the first question without an answer.
  useEffect(() => { reopenRef.current = () => { if (unitId) void openUnitQuiz(); else if (quizId) void resumeQuiz(quizId); }; });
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
    <AppShell role="student" nav={roadmap ? 'home' : 'quiz'} back={roadmap ? { href: roadmap, label: 'Back to the roadmap' } : undefined}>
      {questions.length === 0 && (unitId && (!skipping || resultId || (!skipUnit && !roadmapData.isError)) ? !unitProblem : resuming && (interruptedId || resultId)) && <Loading label="Opening your quiz" lines={6} />}
      {questions.length === 0 && unitProblem && (unitProblem.error
        ? <Notice onRetry={unitProblem.gone ? undefined : openAgain}>{unitProblem.error}</Notice>
        : unitProblem.status === 'making'
          ? <Empty title="The quiz is being made" action={<Button onClick={openAgain}>Check again</Button>}>This takes a few minutes.</Empty>
          : <Empty title="The quiz isn’t ready">Something went wrong while making it. Your faculty can see this and make it again.</Empty>)}

      {skipping && questions.length === 0 && !unitProblem && !resultId && (roadmapData.isError && !skipUnit ? (
        <Notice onRetry={() => void roadmapData.refetch()} retrying={roadmapData.isFetching}>{getErrorMessage(roadmapData.error, 'Couldn’t open the unit.')}</Notice>
      ) : skipUnit && (skipUnit.skip || starting ? (
        <div className={styles.skip}>
          <div className={styles.skipText}>
            <h1 className={styles.score}>Already know this unit?</h1>
            <p>Take a short quiz on it now. Get 60% or more right and the unit is stamped as skipped: no reading, no flashcards, and the next unit opens.</p>
            <p>You have one try. If it doesn’t work out nothing is lost: you study the unit as usual, and the questions you missed are kept for revision.</p>
            <div className={styles.actions}>
              <Button variant="primary" busy={starting} disabled={starting} onClick={() => { setStarting(true); void openUnitQuiz(); }}>{skipUnit.skip === 'started' ? 'Go on with the quiz' : 'Start the quiz'}</Button>
              <ButtonLink href={studyHref(quizCourse || searchParams.get('course')!, unitId!, exam)}>{skipUnit.steps.read === 'done' ? studyLabel : 'Read it instead'}</ButtonLink>
            </div>
          </div>
          <SkipSlip title={skipUnit.title} steps={skipUnit.steps} />
        </div>
      ) : (
        <Empty title={skipUnit.skipped ? 'You’ve skipped this unit' : skipUnit.steps.quiz !== 'locked' ? 'You’ve already studied this unit' : 'You’ve used your try at skipping this unit'}
          action={skipUnit.steps.quiz === 'open'
            ? <ButtonLink variant="primary" href={unitQuizHref(searchParams.get('course')!, unitId!, exam)}>Take the quiz</ButtonLink>
            : <ButtonLink variant="primary" href={roadmap!}>Back to the roadmap</ButtonLink>} />
      )))}

      {questions.length === 0 && !unitId && !(resuming && (interruptedId || resultId)) && (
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
                  {openQuiz && (
                    <section className={styles.suggestion} aria-labelledby="open-title">
                      <div>
                        <p className={styles.small}>Unfinished quiz</p>
                        <h2 id="open-title" className={styles.suggestionTopic}>{openQuiz.topic}</h2>
                        <p>{openQuiz.answered} of {openQuiz.total} answered.</p>
                      </div>
                      <div className={styles.actions}>
                        <Button variant="quiet" onClick={() => void discardOpenQuiz(openQuiz.quiz_id)} busy={discarding} disabled={resuming || discarding}>Discard</Button>
                        <Button variant="primary" onClick={() => void resumeQuiz(openQuiz.quiz_id)} busy={resuming} disabled={resuming || discarding || loading || adaptiveLoading}>Continue quiz</Button>
                      </div>
                    </section>
                  )}
                  {suggestion?.topic && (
                    <section className={styles.suggestion} aria-labelledby="suggestion-title">
                      <div>
                        <p className={styles.small}>Suggested for you</p>
                        <h2 id="suggestion-title" className={styles.suggestionTopic}>
                          <Mark value={suggestion.mastery} colour={colour}>{suggestion.topic}</Mark>
                        </h2>
                        <p>{ADAPTIVE_REASONS[suggestion.reason]}</p>
                      </div>
                      <Button variant={openQuiz ? 'secondary' : 'primary'} busy={adaptiveLoading} disabled={loading || adaptiveLoading} onClick={handleAdaptive}>
                        {adaptiveLoading ? 'Writing questions…' : 'Start this quiz'}
                      </Button>
                    </section>
                  )}

                  <section className={styles.form} aria-labelledby="own-title">
                    <h2 id="own-title" className={styles.sectionTitle}>Make your own</h2>
                    <Combobox
                      id="quiz-topic"
                      label="Topic"
                      value={pickedTopic?.value ?? selectedTopic}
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
                        variant={openQuiz || suggestion?.topic ? 'secondary' : 'primary'}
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
                      {history.map(({ latest: sq, attempts, best }) => (
                          <li key={sq.id}>
                            <div className={styles.historyText}>
                              <p className={styles.historyTopic}><Mark value={percent(sq) / 100} colour={colour}>{sq.topic}</Mark></p>
                              <p className={styles.small}>{sq.score} of {sq.total} correct, {friendlyDate(sq.created_at).replace(/^[TY]/, c => c.toLowerCase())}</p>
                              {attempts > 1 && <p className={styles.small}>{attempts} attempts, best {best}%</p>}
                            </div>
                            <Button size="sm" onClick={() => handleRetake(sq)} disabled={retakePending || sq.question_count === 0} aria-label={`Retake ${sq.topic}`}>Retake</Button>
                            <button type="button" className={styles.iconBtn} onClick={() => setToDelete(sq)} aria-label={attempts > 1 ? `Delete latest attempt at ${sq.topic}` : `Delete quiz ${sq.topic}`} title="Delete">
                              <Trash2 size={17} aria-hidden="true" />
                            </button>
                          </li>
                      ))}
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
              {unitId ? <Tag title="Difficulty">{difficultyName(q.bloom_level)}</Tag> : bloomName(q.bloom_level) && <Tag title="Bloom’s level">{bloomName(q.bloom_level)}</Tag>}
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
          {q.item_id && <div><ReportItem key={q.item_id} course={quizCourse} itemId={q.item_id} kind="question" onFixed={answered ? undefined : () => reopenRef.current()} /></div>}
        </div>
      )}

      {showResults && (
        <div className={styles.run}>
          {skipResult ? (
            <div className={styles.skip}>
              <div className={styles.skipText}>
                <h1 ref={resultsHeadingRef} tabIndex={-1} className={styles.score}>{skipResult.passed ? 'You know this unit' : 'This one needs a bit of study'}</h1>
                <p>{skipResult.passed
                  ? 'It’s skipped, and the next unit is open. You can still read it and use its flashcards whenever you like.'
                  : 'Nothing is lost. Go through the unit as usual, starting with what you see circled. The questions you missed are below, with their answers. They are kept for revision too.'}</p>
                <div className={styles.actions}>
                  {!skipResult.passed && <ButtonLink variant="primary" href={studyHref(quizCourse, unitId!, exam)}>{studyLabel}</ButtonLink>}
                  <ButtonLink variant={skipResult.passed ? 'primary' : 'secondary'} href={roadmap!}>Back to the roadmap</ButtonLink>
                </div>
              </div>
              <SkipSlip title={quizTopic} steps={skipUnit?.steps} result={{ ...skipResult, score: correctCount, total: questions.length }} fresh={fresh} />
            </div>
          ) : <header>
            <h1 ref={resultsHeadingRef} tabIndex={-1} className={styles.score}>
              <Mark value={scorePct / 100} colour={colour}>{correctCount} of {questions.length} correct</Mark>
            </h1>
            <p className={styles.scoreText}>
              {quizTopic}, in {duration(timer)}{averageTime != null && questions.length > 1 && `, about ${duration(averageTime)} a question`}.{' '}
              {skipping ? '' : scorePct >= 80 ? 'You know this well.' : scorePct >= 60 ? 'Nearly there. Look over the ones you missed.' : 'Read the explanations, ask the tutor, then try again.'}
            </p>
          </header>}

          {stepReward && <StepReward reward={stepReward} />}

          {!skipping && <div className={styles.actions}>
            {roadmap && <ButtonLink variant="primary" href={roadmap}>Back to the roadmap</ButtonLink>}
            <Button variant={roadmap ? 'secondary' : 'primary'} onClick={handlePracticeAgain} busy={retakePending} disabled={!saved || retakePending}>Retake this quiz</Button>
            {!roadmap && <Button onClick={handleExitToBuilder}>New quiz</Button>}
            {!roadmap && correctCount < questions.length && (
              <ButtonLink href={`/student/flashcards?course=${encodeURIComponent(quizCourse)}&topic=${encodeURIComponent(quizTopic)}`}>Make flashcards on this</ButtonLink>
            )}
          </div>}
          {saving && <span className={styles.small} role="status">Saving your results…</span>}
          {saveFailed && !saving && (
            <Notice onRetry={() => void saveResults(questions)}>Your results weren’t saved, so they don’t count towards your progress yet.</Notice>
          )}

          {byLevel.length > 1 && (
            <dl className={styles.byLevel} aria-label="Score by kind of question">
              {byLevel.map(b => <div key={b.label}><dt>{b.label}</dt><dd>{b.right} of {b.total}</dd></div>)}
            </dl>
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
                    {(!item.is_correct || item.item_id) && (
                      <div className={styles.actions}>
                        {/* Once saved, the results can be opened again on the way back. */}
                        {saved && !item.is_correct && <SourceLink course={quizCourse} source={item.source} id={`question-${idx}`} about={item.question} />}
                        {!item.is_correct && (
                          <ButtonLink size="sm" variant="quiet" href={askHref(quizCourse, `Help me understand this quiz question I got wrong: ${item.question}`)}>
                            Ask the tutor about this
                          </ButtonLink>
                        )}
                        {item.item_id && <ReportItem course={quizCourse} itemId={item.item_id} kind="question" about={item.question} />}
                      </div>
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
        <p>Your answers so far are kept. You can continue this quiz for 24 hours. It’s scored once you finish it.{skipping && ' There is no second try after that.'}</p>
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
