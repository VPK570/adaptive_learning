"use client";

import React, { useEffect, useMemo, useState, useRef } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import AppShell from '@/app/components/AppShell';
import Combobox from '@/app/components/Combobox';
import { flashcardsApi } from '@/lib/api/flashcards';
import { coursesApi } from '@/lib/api/courses';
import { Sparkles } from 'lucide-react';
import type { Flashcard, SavedFlashcardSet, RewardSummary } from '@/lib/api/types';
import { curriculumTopicOptions, findTopicOption } from '@/lib/topics';
import { announceBadges, announceRewards, courseOptionLabel, mergeRewards, refreshRewards, resolveCourse } from '@/lib/rewards';
import { getErrorMessage } from '@/lib/errors';
import { useToast } from '@/app/components/ToastContext';
import ConfirmDialog, { DeleteIconButton } from '@/app/components/ConfirmDialog';
import { useOptimisticDelete } from '@/lib/useOptimisticDelete';
import styles from './Flashcards.module.css';

// Topics carry no Bloom level (#105); decks default to Remember until the student picks a level.
const DEFAULT_LEVEL = '1';

// Must match the backend limits (backend/app/validation.py MAX_TOPIC_LENGTH, schemas.FlashcardRequest.count).
const MAX_TOPIC_LENGTH = 100;
const MIN_CARDS = 5;
const MAX_CARDS = 20;
// Shared with the quiz page so both open on the course the student last used.
const LAST_COURSE_KEY = 'student:lastCourse';

function readLastCourse(): string {
  try { return typeof window !== 'undefined' ? window.localStorage.getItem(LAST_COURSE_KEY) || '' : ''; } catch { return ''; }
}

function newSessionId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') return `fc-${crypto.randomUUID()}`;
  return `fc-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

export default function FlashcardsPage() {
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const courseParam = searchParams.get('course') || '';
  const topicParam = (searchParams.get('topic') || '').slice(0, MAX_TOPIC_LENGTH);

  const [phase, setPhase] = useState<'config' | 'studying' | 'results'>('config');
  // Topic and level choices belong to one course; switching course drops them.
  const [topicChoice, setTopicChoice] = useState<{ course: string; topic: string } | null>(null);
  const [levelChoice, setLevelChoice] = useState<{ course: string; level: string } | null>(null);
  const [count, setCount] = useState(15);
  const [cards, setCards] = useState<Flashcard[]>([]);
  const [deckTopic, setDeckTopic] = useState('');
  // Curriculum topic id of the deck being studied, if it came from the picker (#166).
  const [deckTopicId, setDeckTopicId] = useState<string | undefined>(undefined);
  const [currentIdx, setCurrentIdx] = useState(0);
  const [isFlipped, setIsFlipped] = useState(false);
  const [cardResults, setCardResults] = useState<boolean[]>([]);
  const [activeSetId, setActiveSetId] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [recordState, setRecordState] = useState<'idle' | 'pending' | 'done' | 'failed'>('idle');
  const [savingSet, setSavingSet] = useState(false);
  const [error, setError] = useState('');
  const [elapsed, setElapsed] = useState(0);
  const startTime = useRef(0);
  // One id per study run: the server ignores a card logged twice in the same run.
  const sessionIdRef = useRef('');
  /** Session whose first card review already refreshed the saved-sets list. */
  const studiedSessionRef = useRef('');
  const sessionRewardsRef = useRef<RewardSummary | null>(null);
  // Per-card /review calls still in flight; /record waits for them so the two never race.
  const pendingReviewsRef = useRef<Set<Promise<void>>>(new Set());
  const cardShownAt = useRef(0);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const phaseRef = useRef(phase);
  const isFlippedRef = useRef(isFlipped);
  const handleKnownRef = useRef<(known: boolean) => void>(() => {});
  // Guards against double clicks / key repeats before React re-renders.
  const busyRef = useRef(false);
  const ratedIdxRef = useRef(-1);
  const recordingRef = useRef(false);
  const generateAbortRef = useRef<AbortController | null>(null);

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

  const { data: savedSets = [] } = useQuery({
    queryKey: ['flashcards-saved', courseCode],
    queryFn: () => flashcardsApi.listSaved(courseCode),
    enabled: !!courseCode,
    staleTime: 30_000,
  });

  const [deckToDelete, setDeckToDelete] = useState<SavedFlashcardSet | null>(null);
  const deleteDeck = useOptimisticDelete<SavedFlashcardSet>(
    ['flashcards-saved', courseCode],
    flashcardsApi.deleteSaved,
    { success: 'Study set deleted.', error: 'Could not delete this study set.' },
  );
  const confirmDeleteDeck = () => {
    if (!deckToDelete) return;
    const id = deckToDelete.id;
    setDeckToDelete(null);
    if (id === activeSetId) setActiveSetId(null);
    void deleteDeck(id);
  };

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
  const levelTouched = !!levelChoice && levelChoice.course === courseCode;
  // The dropdown shows exactly what will be sent: the student's pick ('' = any level), else the default.
  const bloomLevel = levelTouched ? levelChoice!.level : DEFAULT_LEVEL;

  // The backend needs a topic; "Any topic" decks cover the whole course.
  const requestTopic = (pickedTopic?.label || selectedTopic.trim() || course?.course_name || courseCode).slice(0, MAX_TOPIC_LENGTH);

  useEffect(() => {
    if (phase === 'studying') {
      startTime.current = Date.now();
      cardShownAt.current = Date.now();
      sessionIdRef.current = newSessionId();
      sessionRewardsRef.current = null;
      pendingReviewsRef.current = new Set();
      timerRef.current = setInterval(() => {
        setElapsed(Math.floor((Date.now() - startTime.current) / 1000));
      }, 1000);
    } else {
      clearInterval(timerRef.current);
    }
    return () => clearInterval(timerRef.current);
  }, [phase]);

  // Abort a pending generation if the student leaves the page.
  useEffect(() => () => generateAbortRef.current?.abort(), []);

  const knownCount = cardResults.filter(Boolean).length;

  // Updates the set's totals (times studied, best recall). Cards are logged one by one as they are
  // rated; `results` lets the server fill in any card whose /review call failed.
  const recordProgress = async (setId: string, results: boolean[], total: number) => {
    if (recordingRef.current) return;
    recordingRef.current = true;
    setRecordState('pending');
    try {
      // Let the last card's /review land first: its rewards are merged below, and the server
      // then sees that card as already logged instead of racing two writes for it.
      await Promise.allSettled(Array.from(pendingReviewsRef.current));
      // Same session id as the per-card reviews, so cards already logged are not counted twice.
      const res = await flashcardsApi.record(setId, {
        known_count: results.filter(Boolean).length, total, results, session_id: sessionIdRef.current,
      });
      setRecordState('done');
      queryClient.invalidateQueries({ queryKey: ['flashcards-saved'] });
      void refreshRewards(queryClient);
      announceRewards(showToast, mergeRewards(sessionRewardsRef.current, res.rewards));
      sessionRewardsRef.current = null;
    } catch (e) {
      setRecordState('failed');
      showToast(getErrorMessage(e, 'Failed to record your progress.'), 'error');
    } finally {
      recordingRef.current = false;
    }
  };

  const handleKnown = (known: boolean) => {
    if (cardResults.length !== currentIdx || ratedIdxRef.current === currentIdx) return;
    ratedIdxRef.current = currentIdx;
    const results = [...cardResults, known];
    setCardResults(results);
    if (activeSetId) {
      const pending = pendingReviewsRef.current;
      const review: Promise<void> = flashcardsApi.review(activeSetId, {
        card_index: currentIdx,
        rating: known ? 'good' : 'again',
        session_id: sessionIdRef.current,
        latency_ms: Math.max(0, Date.now() - cardShownAt.current),
        client_ts: new Date().toISOString(),
      }).then(res => {
        // The first review of a session marks the set studied in "Recent Study Sets", even if the
        // session is then left unfinished.
        if (res.recorded && studiedSessionRef.current !== res.session_id) {
          studiedSessionRef.current = res.session_id;
          void queryClient.invalidateQueries({ queryKey: ['flashcards-saved'] });
        }
        if (!res.rewards) return;
        sessionRewardsRef.current = mergeRewards(sessionRewardsRef.current, { ...res.rewards, new_badges: [] });
        announceBadges(showToast, res.rewards.new_badges);
        void refreshRewards(queryClient);
      }).catch(() => { /* /record re-sends this card */ })
        .finally(() => { pending.delete(review); });
      pending.add(review);
    }
    cardShownAt.current = Date.now();
    if (currentIdx < cards.length - 1) {
      // The card element is keyed by index, so the next card mounts face-up without
      // animating back (which used to reveal the next answer mid-flip).
      setIsFlipped(false);
      setCurrentIdx(i => i + 1);
    } else {
      setPhase('results');
      if (activeSetId) void recordProgress(activeSetId, results, cards.length);
    }
  };

  useEffect(() => {
    phaseRef.current = phase;
    isFlippedRef.current = isFlipped;
    handleKnownRef.current = handleKnown;
  });

  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (phaseRef.current !== 'studying') return;
      if (e.altKey || e.ctrlKey || e.metaKey) return;
      const target = e.target as HTMLElement | null;
      // Leave typing and other buttons alone; the card itself handles its own keys.
      if (target?.closest('input, textarea, select, [contenteditable="true"], [role="dialog"]')) return;
      if (target && target.tagName === 'BUTTON') return;
      if (e.code === 'Space') {
        // The focused card handles Space itself.
        if (target?.closest('[data-flashcard]')) return;
        e.preventDefault();
        setIsFlipped(v => !v);
        return;
      }
      if (isFlippedRef.current && !e.repeat) {
        if (e.code === 'ArrowRight' || e.code === 'KeyD') handleKnownRef.current(true);
        if (e.code === 'ArrowLeft' || e.code === 'KeyA') handleKnownRef.current(false);
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, []);

  const beginStudy = (deck: Flashcard[], setId: string | null, topicName: string, topicId?: string) => {
    setCards(deck);
    setDeckTopic(topicName);
    setDeckTopicId(topicId);
    setCurrentIdx(0);
    setIsFlipped(false);
    setCardResults([]);
    setElapsed(0);
    setActiveSetId(setId);
    setRecordState('idle');
    ratedIdxRef.current = -1;
    setPhase('studying');
  };

  const handleGenerate = async () => {
    if (busyRef.current || !courseCode) return;
    busyRef.current = true;
    setLoading(true);
    setError('');
    const controller = new AbortController();
    generateAbortRef.current = controller;
    const topicName = requestTopic;
    const topicId = pickedTopic?.value;
    try {
      const result = await flashcardsApi.generate({
        course_code: courseCode,
        topic: topicName,
        topic_id: topicId,
        count: Math.min(MAX_CARDS, Math.max(MIN_CARDS, count)),
        bloom_levels: bloomLevel ? [parseInt(bloomLevel, 10)] : undefined,
      }, controller.signal);
      if (!result.length) {
        setError('No cards were generated. Try a different topic.');
        return;
      }
      // Save the deck straight away so every card review and the session score are recorded.
      let setId: string | null = null;
      try {
        setId = (await flashcardsApi.save({ course_code: courseCode, topic: topicName, topic_id: topicId, cards: result })).id;
        queryClient.invalidateQueries({ queryKey: ['flashcards-saved'] });
      } catch (e) {
        showToast(getErrorMessage(e, 'Could not save this deck. Your progress won\u2019t be recorded until you save it.'), 'error');
      }
      beginStudy(result, setId, topicName, topicId);
    } catch (e) {
      if (!controller.signal.aborted) setError(getErrorMessage(e, 'Failed to generate cards. Please try again.'));
    } finally {
      busyRef.current = false;
      generateAbortRef.current = null;
      setLoading(false);
    }
  };

  const cancelGenerate = () => generateAbortRef.current?.abort();

  // Only needed when the automatic save after generating failed.
  const handleSave = async () => {
    if (savingSet || activeSetId) return;
    setSavingSet(true);
    try {
      const { id } = await flashcardsApi.save({
        course_code: courseCode,
        topic: deckTopic || requestTopic,
        topic_id: deckTopic ? deckTopicId : pickedTopic?.value,
        cards,
      });
      setActiveSetId(id);
      queryClient.invalidateQueries({ queryKey: ['flashcards-saved'] });
      showToast('Saved to your study sets.', 'success');
      if (phase === 'results') void recordProgress(id, cardResults, cards.length);
    } catch (e) {
      showToast(getErrorMessage(e, 'Failed to save this set.'), 'error');
    } finally {
      setSavingSet(false);
    }
  };

  const reset = () => {
    setPhase('config');
    setCards([]);
    setCurrentIdx(0);
    setIsFlipped(false);
    setCardResults([]);
    setElapsed(0);
    setActiveSetId(null);
    setRecordState('idle');
  };

  const restart = () => {
    setCurrentIdx(0);
    setIsFlipped(false);
    setCardResults([]);
    setElapsed(0);
    setRecordState('idle');
    ratedIdxRef.current = -1;
    setPhase('studying');
  };

  const handleStudySaved = (set: SavedFlashcardSet) => {
    if (!set.cards?.length) return;
    beginStudy(set.cards, set.id, set.topic);
  };

  const formatTime = (s: number) => {
    const m = Math.floor(s / 60);
    const sec = s % 60;
    return `${m}m ${sec.toString().padStart(2, '0')}s`;
  };

  const progress = cards.length ? (cardResults.length / cards.length) * 100 : 0;
  const recallPct = cards.length ? Math.round((knownCount / cards.length) * 100) : 0;
  const resultMessage = recallPct >= 80
    ? `Great work! You knew ${recallPct}% of the cards in this deck.`
    : recallPct >= 50
      ? `Good progress. You knew ${recallPct}% of the cards; practise the rest again.`
      : `You knew ${recallPct}% of the cards. Another round will help these stick.`;
  const card = cards[currentIdx];

  return (
    <AppShell navRole="student" activeNavKey="flashcards" topBarVariant="search">
      <div className={styles.container}>
        {phase === 'config' && (
          <>
            <div className={styles.header}>
              <h1>Flashcard Generator</h1>
              <p>Leverage AI to synthesize complex course materials into active-recall study sets. Select your parameters below to begin.</p>
            </div>
            <div className={styles.configGrid}>
              <div className={styles.configPanel}>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-6)' }}>
                  <div className={styles.formRow}>
                    <label htmlFor="fc-course">Select Course</label>
                    {!coursesLoading && courses.length === 0 ? (
                      <p className={styles.emptyHint}>You aren&apos;t enrolled in any courses yet.</p>
                    ) : (
                      <select id="fc-course" value={courseCode} onChange={e => selectCourse(e.target.value)} disabled={!courses.length}>
                        {courses.map(c => (
                          <option key={c.course_code} value={c.course_code}>{courseOptionLabel(c)}</option>
                        ))}
                      </select>
                    )}
                  </div>
                  <div className={styles.formRow}>
                    <Combobox
                      id="fc-topic"
                      label="Topic Focus"
                      labelClassName={styles.fieldLabel}
                      value={pickedTopic?.value ?? selectedTopic}
                      onChange={value => setTopicChoice({ course: courseCode, topic: value })}
                      options={topicOpts}
                      anyOptionLabel="Any topic (whole course)"
                      allowCustom
                      maxLength={MAX_TOPIC_LENGTH}
                      placeholder="Any topic, or type your own"
                      emptyMessage="No approved curriculum yet. Type your own topic."
                      disabled={!courseCode}
                    />
                  </div>
                  <div className={styles.formRow}>
                    <span id="fc-count-label" className={styles.fieldLabel}>Card Count</span>
                    <div className={styles.counter} role="group" aria-labelledby="fc-count-label">
                      <button type="button" className={styles.counterBtn} aria-label="Fewer cards" disabled={count <= MIN_CARDS} onClick={() => setCount(c => Math.max(MIN_CARDS, c - 1))}>-</button>
                      <span className={styles.counterValue} aria-live="polite">{count}</span>
                      <button type="button" className={styles.counterBtn} aria-label="More cards" disabled={count >= MAX_CARDS} onClick={() => setCount(c => Math.min(MAX_CARDS, c + 1))}>+</button>
                    </div>
                  </div>
                  <div className={styles.formRow}>
                    <label htmlFor="fc-level">Cognitive Level</label>
                    <select id="fc-level" value={bloomLevel} onChange={e => setLevelChoice({ course: courseCode, level: e.target.value })}>
                      <option value="">Any level</option>
                      <option value="1">Bloom&apos;s: Remember</option>
                      <option value="2">Bloom&apos;s: Understand</option>
                      <option value="3">Bloom&apos;s: Apply</option>
                      <option value="4">Bloom&apos;s: Analyze</option>
                      <option value="5">Bloom&apos;s: Evaluate</option>
                      <option value="6">Bloom&apos;s: Create</option>
                    </select>
                  </div>
                </div>
                <button type="button" className={styles.genBtn} onClick={handleGenerate} disabled={loading || !courseCode}>
                  {loading ? 'Generating… this can take up to a minute' : 'Generate Smart Deck'}
                </button>
                {loading && (
                  <button type="button" className={styles.linkBtn} onClick={cancelGenerate}>Cancel</button>
                )}
                <p className={styles.errorText} role="alert">{error}</p>
              </div>
              <div className={styles.historyPanel}>
                <h3>Recent Study Sets</h3>
                <div className={styles.customScrollbar}>
                  {savedSets.map(set => (
                    <div key={set.id} className={styles.historyCard}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                        <span className={styles.historyCardCode}>{set.course_code}</span>
                        <DeleteIconButton label={`Delete study set: ${set.topic}`} onClick={() => setDeckToDelete(set)} />
                      </div>
                      <p className={styles.historyTopic} title={set.topic}>{set.topic}</p>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                        <span className={styles.historyCode}>
                          {set.times_studied ? `Studied ×${set.times_studied}` : set.last_studied_at ? 'Studied' : 'Not studied yet'}
                          {set.best_recall != null ? ` · Best ${set.best_recall}%` : ''}
                        </span>
                        <button type="button" className={styles.studyBtn} onClick={() => handleStudySaved(set)} disabled={!set.cards?.length}>
                          Study
                        </button>
                      </div>
                      <p className={styles.historyDate}>{new Date(set.created_at).toLocaleDateString()}</p>
                    </div>
                  ))}
                  {!savedSets.length && <p className={styles.emptyHint}>No saved sets yet.</p>}
                </div>
              </div>
            </div>
          </>
        )}

        {phase === 'studying' && card && (
          <div className={styles.studyingSection}>
            <div className={styles.studyHeader}>
              <button type="button" onClick={reset} className={styles.exitBtn}>
                Exit Session
              </button>
              <div style={{ display: 'flex', alignItems: 'center', gap: 16 }}>
                <span className={styles.cardCounter}>Card {currentIdx + 1} of {cards.length}</span>
                <div className={styles.progressBar} role="progressbar" aria-label="Cards rated" aria-valuemin={0} aria-valuemax={cards.length} aria-valuenow={cardResults.length}>
                  <div className={styles.progressFill} style={{ width: `${progress}%` }} />
                </div>
              </div>
            </div>

            <div
              className={styles.flashcard3d}
              data-flashcard
              role="button"
              tabIndex={0}
              aria-pressed={isFlipped}
              aria-label={isFlipped ? 'Show question' : 'Show answer'}
              onClick={() => setIsFlipped(v => !v)}
              onKeyDown={e => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  if (!e.repeat) setIsFlipped(v => !v);
                }
              }}
            >
              <div key={currentIdx} className={`${styles.flashcardInner} ${isFlipped ? styles.flipped : ''}`}>
                <div className={styles.cardFront} aria-hidden={isFlipped}>
                  <div className={styles.cardFace}>
                    <span className={styles.cardLabel}>Question</span>
                    <div className={styles.cardContent}>{card.question}</div>
                    <p className={styles.revealHint}>Click or press Space to reveal the answer</p>
                  </div>
                </div>
                <div className={styles.cardBack} aria-hidden={!isFlipped}>
                  <div className={styles.cardFace}>
                    <span className={styles.cardLabel} style={{ color: 'var(--color-secondary)' }}>Answer</span>
                    <div className={styles.cardContent}>{card.answer}</div>
                  </div>
                </div>
              </div>
            </div>

            <div className={`${styles.actionButtons} ${!isFlipped ? styles.actionButtonsHidden : ''}`}>
              <button type="button" className={`${styles.actionBtn} ${styles.actionBtnLearning}`} onClick={() => handleKnown(false)} tabIndex={isFlipped ? 0 : -1}>
                Still Learning <span className={styles.keyHint} aria-hidden="true">←</span>
              </button>
              <button type="button" className={`${styles.actionBtn} ${styles.actionBtnGotIt}`} onClick={() => handleKnown(true)} tabIndex={isFlipped ? 0 : -1}>
                Got It <span className={styles.keyHint} aria-hidden="true">→</span>
              </button>
            </div>
            <p className={styles.shortcutHint}>Space to flip · ← still learning · → got it</p>
          </div>
        )}

        {phase === 'results' && (
          <div className={styles.resultsSection}>
            <div>
              <div className={styles.resultsIcon}>
                <Sparkles size={48} style={{ color: 'var(--color-primary)' }} aria-hidden="true" />
              </div>
              <h2>Session Complete</h2>
              <p>{resultMessage}</p>
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
              <div className={styles.resultStat}>
                <p className={styles.resultStatLabel}>Time Spent</p>
                <p className={styles.resultStatValue} style={{ color: 'var(--color-primary)' }}>{formatTime(elapsed)}</p>
              </div>
              <div className={styles.resultStat}>
                <p className={styles.resultStatLabel}>Recall Rate</p>
                <p className={styles.resultStatValue} style={{ color: 'var(--color-secondary)' }}>{knownCount} / {cards.length}</p>
              </div>
            </div>
            {activeSetId ? (
              <>
                <p className={styles.emptyHint} role="status">
                  {recordState === 'pending' && 'Saving your progress…'}
                  {recordState === 'done' && 'Progress saved.'}
                  {recordState === 'failed' && 'Your progress couldn\u2019t be saved.'}
                </p>
                {recordState === 'failed' && (
                  <button type="button" className={styles.genBtn} onClick={() => void recordProgress(activeSetId, cardResults, cards.length)}>
                    Retry saving progress
                  </button>
                )}
              </>
            ) : (
              <button type="button" className={styles.genBtn} onClick={handleSave} disabled={savingSet}>
                {savingSet ? 'Saving…' : 'Save to My Collections'}
              </button>
            )}
            <button type="button" className={styles.secondaryBtn} onClick={restart}>Practice Again</button>
            <button type="button" className={styles.textBtn} onClick={reset}>Exit to Study Sets</button>
          </div>
        )}
      </div>

      <ConfirmDialog
        isOpen={!!deckToDelete}
        onClose={() => setDeckToDelete(null)}
        onConfirm={confirmDeleteDeck}
        title="Delete study set?"
      >
        <p>
          &ldquo;{deckToDelete?.topic}&rdquo; and its cards will be removed from your study sets. Reviews you
          already did still count toward your progress.
        </p>
      </ConfirmDialog>
    </AppShell>
  );
}
