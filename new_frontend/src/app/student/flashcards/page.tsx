"use client";

import React, { useEffect, useMemo, useState, useRef } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useSearchParams } from 'next/navigation';
import { List, Shuffle, Trash2 } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import Combobox from '@/app/components/Combobox';
import { StudyText } from '@/app/components/Markdown';
import Modal from '@/app/components/Modal';
import { useToast } from '@/app/components/ToastContext';
import { Button, CoursePicker, Empty, Loading, Mark, Notice, PageHead, Stepper, Stroke } from '@/app/components/ui';
import { flashcardsApi } from '@/lib/api/flashcards';
import type { Flashcard, SavedFlashcardSet, RewardSummary } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { markerFor } from '@/lib/markers';
import { curriculumQuery, useCourseChoice, useCourses } from '@/lib/queries';
import { announceBadges, announceRewards, mergeRewards, refreshRewards } from '@/lib/rewards';
import { BLOOM_LEVELS, duration, friendlyDate, MAX_TOPIC_LENGTH } from '@/lib/study';
import { curriculumTopicOptions, findTopicOption } from '@/lib/topics';
import { useStudyTime } from '@/lib/useStudyTime';
import styles from './Flashcards.module.css';

// Topics carry no Bloom level (#105); decks default to Remember until the student picks a level.
const DEFAULT_LEVEL = '1';

// Must match the backend limit (schemas.FlashcardRequest.count).
const MIN_CARDS = 5;
const MAX_CARDS = 20;

function newSessionId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') return `fc-${crypto.randomUUID()}`;
  return `fc-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

const inOrder = (deck: Flashcard[]) => deck.map((_, i) => i);

function shuffled(order: number[]): number[] {
  const out = [...order];
  for (let i = out.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [out[i], out[j]] = [out[j], out[i]];
  }
  return out;
}

export default function FlashcardsPage() {
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const searchParams = useSearchParams();
  const topicParam = (searchParams.get('topic') || '').slice(0, MAX_TOPIC_LENGTH);

  const [phase, setPhase] = useState<'config' | 'studying' | 'results'>('config');
  // Topic and level choices belong to one course; switching course drops them.
  const [topicChoice, setTopicChoice] = useState<{ course: string; topic: string } | null>(null);
  const [levelChoice, setLevelChoice] = useState<{ course: string; level: string } | null>(null);
  const [count, setCount] = useState(15);
  const [cards, setCards] = useState<Flashcard[]>([]);
  /** The cards of this round as indexes into the deck: all of them, shuffled, or only the ones missed. */
  const [round, setRound] = useState<number[]>([]);
  const [viewing, setViewing] = useState<SavedFlashcardSet | null>(null);
  const [deckTopic, setDeckTopic] = useState('');
  /** Curriculum topic id of the deck, when its topic came from the picker. */
  const [deckTopicId, setDeckTopicId] = useState<string | undefined>(undefined);
  // Course the deck was made for: the picker can change while it is being generated.
  const [deckCourse, setDeckCourse] = useState('');
  const [currentIdx, setCurrentIdx] = useState(0);
  const [isFlipped, setIsFlipped] = useState(false);
  const [cardResults, setCardResults] = useState<boolean[]>([]);
  const [activeSetId, setActiveSetId] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [recordState, setRecordState] = useState<'idle' | 'pending' | 'done' | 'failed' | 'lost'>('idle');
  const [savingSet, setSavingSet] = useState(false);
  const [error, setError] = useState('');
  const [elapsed, setElapsed] = useState(0);
  const [toDelete, setToDelete] = useState<SavedFlashcardSet | null>(null);
  const [deleting, setDeleting] = useState(false);
  const startTime = useRef(0);
  // One id per study run: the server ignores a card logged twice in the same run.
  const sessionIdRef = useRef('');
  /** Session whose first card review already refreshed the saved-sets list. */
  const studiedSessionRef = useRef('');
  const sessionRewardsRef = useRef<RewardSummary | null>(null);
  // Per-card /review calls still in flight; /record waits for them so the two never race.
  const pendingReviewsRef = useRef<Set<Promise<void>>>(new Set());
  /** Reviews of this round that never reached the server. */
  const lostReviewsRef = useRef(0);
  const cardShownAt = useRef(0);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const phaseRef = useRef(phase);
  const isFlippedRef = useRef(isFlipped);
  const handleKnownRef = useRef<(known: boolean) => void>(() => {});
  // Guards against double clicks / key repeats before React re-renders.
  const busyRef = useRef(false);
  const ratedIdxRef = useRef(-1);
  const recordingRef = useRef('');  // session id being recorded, '' when idle
  const savingSetRef = useRef(false);
  const cardRef = useRef<HTMLDivElement>(null);
  const resultsHeadingRef = useRef<HTMLHeadingElement>(null);
  const generateAbortRef = useRef<AbortController | null>(null);

  const coursesQuery = useCourses();
  const courses = coursesQuery.data ?? [];
  const [courseCode, selectCourse] = useCourseChoice(courses);
  const course = courses.find(c => c.course_code === courseCode);

  const { data: savedSets = [], isPending: setsPending, isError: setsFailed, refetch: refetchSets, isFetching: setsFetching } = useQuery({
    queryKey: ['flashcards-saved', courseCode],
    queryFn: () => flashcardsApi.listSaved(courseCode),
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
  const levelTouched = !!levelChoice && levelChoice.course === courseCode;
  // The dropdown shows exactly what will be sent: the student's pick ('' = any level), else the default.
  const bloomLevel = levelTouched ? levelChoice!.level : DEFAULT_LEVEL;

  // The backend needs a topic; "Any topic" decks cover the whole course.
  const requestTopic = (pickedTopic?.label || selectedTopic.trim() || course?.course_name || courseCode).slice(0, MAX_TOPIC_LENGTH);

  useStudyTime(phase === 'config' ? null : deckCourse, 'flashcards');

  useEffect(() => {
    if (phase === 'studying') {
      startTime.current = Date.now();
      cardShownAt.current = Date.now();
      sessionIdRef.current = newSessionId();
      sessionRewardsRef.current = null;
      lostReviewsRef.current = 0;
      pendingReviewsRef.current = new Set();
      timerRef.current = setInterval(() => {
        setElapsed(Math.floor((Date.now() - startTime.current) / 1000));
      }, 1000);
    } else {
      clearInterval(timerRef.current);
    }
    return () => clearInterval(timerRef.current);
  }, [phase]);

  // Rating a card hides the rating buttons; keep focus on the card (then on the results).
  useEffect(() => {
    if (phase === 'studying') cardRef.current?.focus({ preventScroll: true });
    if (phase === 'results') resultsHeadingRef.current?.focus();
  }, [phase, currentIdx]);

  // Abort a pending generation if the student leaves the page.
  useEffect(() => () => generateAbortRef.current?.abort(), []);

  const knownCount = cardResults.filter(Boolean).length;
  const wholeDeck = round.length === cards.length;

  /** This round's ratings in the order of the deck's cards, as the server stores them. */
  const inDeckOrder = (results: boolean[]) => {
    const out: boolean[] = [];
    round.forEach((cardIndex, i) => { out[cardIndex] = results[i]; });
    return out;
  };

  // A round over the missed cards only: each rating was logged as it was given, and the deck's best
  // round stays the best round over all of it.
  const finishPartial = async () => {
    const sessionId = sessionIdRef.current;
    setRecordState('pending');
    await Promise.allSettled(Array.from(pendingReviewsRef.current));
    if (sessionIdRef.current !== sessionId) return;
    setRecordState(lostReviewsRef.current ? 'lost' : 'done');
    announceRewards(showToast, sessionRewardsRef.current);
    sessionRewardsRef.current = null;
    void refreshRewards(queryClient);
  };

  // Updates the set's totals (times studied, best recall). Cards are logged one by one as they are
  // rated; `results` lets the server fill in any card whose /review call failed.
  const recordProgress = async (setId: string, results: boolean[], total: number) => {
    // Fixed now: "Practise again" can start the next session while this one is still being recorded.
    const sessionId = sessionIdRef.current;
    if (recordingRef.current === sessionId) return;
    recordingRef.current = sessionId;
    const isCurrent = () => sessionIdRef.current === sessionId;
    setRecordState('pending');
    try {
      // Let the last card's /review land first: its rewards are merged below, and the server
      // then sees that card as already logged instead of racing two writes for it.
      await Promise.allSettled(Array.from(pendingReviewsRef.current));
      // Same session id as the per-card reviews, so cards already logged are not counted twice.
      const earned = isCurrent() ? sessionRewardsRef.current : null;
      const res = await flashcardsApi.record(setId, {
        known_count: results.filter(Boolean).length, total, results, session_id: sessionId,
      });
      if (isCurrent()) {
        setRecordState('done');
        sessionRewardsRef.current = null;
      }
      queryClient.invalidateQueries({ queryKey: ['flashcards-saved'] });
      void refreshRewards(queryClient);
      announceRewards(showToast, mergeRewards(earned, res.rewards));
    } catch (e) {
      if (isCurrent()) setRecordState('failed');
      showToast(getErrorMessage(e, 'Failed to record your progress.'), 'error');
    } finally {
      if (recordingRef.current === sessionId) recordingRef.current = '';
    }
  };

  const handleKnown = (known: boolean) => {
    if (cardResults.length !== currentIdx || ratedIdxRef.current === currentIdx) return;
    ratedIdxRef.current = currentIdx;
    const results = [...cardResults, known];
    setCardResults(results);
    const sessionId = sessionIdRef.current;
    if (activeSetId) {
      const pending = pendingReviewsRef.current;
      const review: Promise<void> = flashcardsApi.review(activeSetId, {
        card_index: round[currentIdx],
        rating: known ? 'good' : 'again',
        session_id: sessionId,
        latency_ms: Math.max(0, Date.now() - cardShownAt.current),
        client_ts: new Date().toISOString(),
      }).then(res => {
        // The first review of a session marks the set studied in "Your decks", even if the
        // session is then left unfinished.
        if (res.recorded && studiedSessionRef.current !== res.session_id) {
          studiedSessionRef.current = res.session_id;
          void queryClient.invalidateQueries({ queryKey: ['flashcards-saved'] });
        }
        if (!res.rewards) return;
        if (sessionIdRef.current === sessionId) {
          sessionRewardsRef.current = mergeRewards(sessionRewardsRef.current, { ...res.rewards, new_badges: [] });
        }
        announceBadges(showToast, res.rewards.new_badges);
        void refreshRewards(queryClient);
      }).catch(() => { if (sessionIdRef.current === sessionId) lostReviewsRef.current++; /* /record re-sends it after a whole round */ })
        .finally(() => { pending.delete(review); });
      pending.add(review);
    }
    cardShownAt.current = Date.now();
    if (currentIdx < round.length - 1) {
      // The card element is keyed by index, so the next card mounts face-up without
      // animating back (which used to reveal the next answer mid-flip).
      setIsFlipped(false);
      setCurrentIdx(i => i + 1);
    } else {
      setPhase('results');
      if (activeSetId) void (wholeDeck ? recordProgress(activeSetId, inDeckOrder(results), cards.length) : finishPartial());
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

  const beginStudy = (deck: Flashcard[], setId: string | null, topicName: string, forCourse: string, topicId?: string) => {
    setCards(deck);
    setRound(inOrder(deck));
    setDeckTopic(topicName);
    setDeckTopicId(topicId);
    setDeckCourse(forCourse);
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
      beginStudy(result, setId, topicName, courseCode, topicId);
    } catch (e) {
      if (!controller.signal.aborted) setError(getErrorMessage(e, 'Failed to generate cards. Please try again.'));
    } finally {
      busyRef.current = false;
      generateAbortRef.current = null;
      setLoading(false);
    }
  };

  const confirmDelete = async () => {
    if (!toDelete || deleting) return;
    setDeleting(true);
    try {
      await flashcardsApi.deleteSaved(toDelete.id);
      queryClient.setQueryData<SavedFlashcardSet[]>(['flashcards-saved', courseCode], list => list?.filter(x => x.id !== toDelete.id));
      setToDelete(null);
      showToast('Deck deleted', 'success');
    } catch (e) {
      showToast(getErrorMessage(e, 'Couldn’t delete this deck.'), 'error');
    } finally {
      setDeleting(false);
    }
  };

  const cancelGenerate = () => generateAbortRef.current?.abort();

  // Only needed when the automatic save after generating failed.
  const handleSave = async () => {
    if (savingSetRef.current || activeSetId) return;
    savingSetRef.current = true;
    const sessionId = sessionIdRef.current;
    setSavingSet(true);
    try {
      const { id } = await flashcardsApi.save({ course_code: deckCourse || courseCode, topic: deckTopic || requestTopic, topic_id: deckTopicId, cards });
      queryClient.invalidateQueries({ queryKey: ['flashcards-saved'] });
      showToast('Deck saved', 'success');
      if (sessionIdRef.current !== sessionId || phaseRef.current !== 'results') return;  // left the results meanwhile
      setActiveSetId(id);
      if (wholeDeck) void recordProgress(id, inDeckOrder(cardResults), cards.length);
    } catch (e) {
      showToast(getErrorMessage(e, 'Couldn’t save this deck.'), 'error');
    } finally {
      savingSetRef.current = false;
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

  const restart = (order: number[]) => {
    setRound(order);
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
    beginStudy(set.cards, set.id, set.topic, set.course_code);
  };

  const recall = round.length ? knownCount / round.length : 0;
  const card = cards[round[currentIdx]];
  const missed = round.filter((_, i) => !cardResults[i]);
  const colour = markerFor(deckCourse || courseCode, courses.map(c => c.course_code));

  return (
    <AppShell role="student" nav="flashcards">
      {phase === 'config' && (
        <>
          <PageHead title="Flashcards">Cards written from your course notes. Say the answer, turn the card, and be honest.</PageHead>

          {coursesQuery.isError ? (
            <Notice onRetry={() => coursesQuery.refetch()} retrying={coursesQuery.isFetching}>
              {getErrorMessage(coursesQuery.error, 'Couldn’t load your courses.')}
            </Notice>
          ) : coursesQuery.isSuccess && courses.length === 0 ? (
            <Empty title="You aren’t enrolled in any courses yet">Ask your administrator to enrol you, then you can make decks here.</Empty>
          ) : (
            <>
              <CoursePicker courses={courses} value={courseCode} onChange={selectCourse} />

              <div className={styles.columns}>
                <section aria-labelledby="decks-title">
                  <h2 id="decks-title" className={styles.sectionTitle}>Your decks</h2>
                  {savedSets.length > 0 ? (
                    <ul className={styles.decks}>
                      {savedSets.map(set => (
                        <li key={set.id}>
                          <div className={styles.deckText}>
                            <p className={styles.deckTopic}>
                              <Mark value={(set.best_recall ?? 0) / 100} colour={colour}>{set.topic}</Mark>
                            </p>
                            <p className={styles.small}>
                              {set.cards?.length ?? 0} cards.{' '}
                              {set.best_recall != null ? `Best round: ${set.best_recall}% known.` : set.last_studied_at ? 'Started.' : `Made ${friendlyDate(set.created_at).replace(/^[TY]/, c => c.toLowerCase())}, not studied yet.`}
                            </p>
                          </div>
                          <Button size="sm" onClick={() => handleStudySaved(set)} disabled={!set.cards?.length || loading} aria-label={`Study ${set.topic}`}>Study</Button>
                          <button type="button" className={styles.iconBtn} onClick={() => setViewing(set)} disabled={!set.cards?.length} aria-label={`See the cards of ${set.topic}`} title="See the cards">
                            <List size={18} aria-hidden="true" />
                          </button>
                          <button type="button" className={styles.iconBtn} onClick={() => setToDelete(set)} aria-label={`Delete deck ${set.topic}`} title="Delete">
                            <Trash2 size={17} aria-hidden="true" />
                          </button>
                        </li>
                      ))}
                    </ul>
                  ) : setsFailed ? (
                    <Notice onRetry={() => refetchSets()} retrying={setsFetching}>Couldn’t load your decks.</Notice>
                  ) : setsPending ? (
                    <Loading label="Loading your decks" lines={3} />
                  ) : (
                    <Empty>No decks for this course yet. Make one and it’s kept here.</Empty>
                  )}
                </section>

                <section className={styles.form} aria-labelledby="new-title">
                  <h2 id="new-title" className={styles.sectionTitle}>New deck</h2>
                  <Combobox
                    id="fc-topic"
                    label="Topic"
                    value={pickedTopic?.value ?? selectedTopic}
                    onChange={value => setTopicChoice({ course: courseCode, topic: value })}
                    options={topicOpts}
                    anyOptionLabel="Any topic (whole course)"
                    allowCustom
                    maxLength={MAX_TOPIC_LENGTH}
                    placeholder="Any topic, or type your own"
                    emptyMessage="No topics for this course yet. Type your own."
                    disabled={!courseCode}
                  />
                  <div className={styles.pair}>
                    <div>
                      <label htmlFor="fc-level" className={styles.label}>Difficulty (Bloom’s level)</label>
                      <select id="fc-level" value={bloomLevel} onChange={e => setLevelChoice({ course: courseCode, level: e.target.value })}>
                        <option value="">Any level</option>
                        {BLOOM_LEVELS.map(b => <option key={b.value} value={b.value}>{b.label}</option>)}
                      </select>
                    </div>
                    <Stepper label="Cards" value={count} min={MIN_CARDS} max={MAX_CARDS} onChange={setCount} fewer="Fewer cards" more="More cards" />
                  </div>
                  <div className={styles.actions}>
                    <Button variant="primary" busy={loading} disabled={loading || !courseCode} onClick={handleGenerate}>
                      {loading ? 'Writing cards…' : 'Make deck'}
                    </Button>
                    {loading && <Button variant="quiet" onClick={cancelGenerate}>Cancel</Button>}
                    {loading && <span className={styles.small} role="status">This can take up to a minute.</span>}
                  </div>
                  {error && <Notice>{error}</Notice>}
                </section>
              </div>
            </>
          )}
        </>
      )}

      {phase === 'studying' && card && (
        <div className={styles.study}>
          <header className={styles.studyHead}>
            <div className={styles.studyTop}>
              <h1 className={styles.studyTopic}>{deckTopic}</h1>
              <Button size="sm" variant="quiet" className={styles.stop} onClick={reset}>Stop studying</Button>
            </div>
            <Stroke percent={(cardResults.length / round.length) * 100} label="Cards rated" colour={colour} />
            <div className={styles.studyTop}>
              <p className={styles.small}>Card {currentIdx + 1} of {round.length}</p>
              {currentIdx === 0 && !isFlipped && round.length > 2 && (
                <button type="button" className={styles.shuffle} onClick={() => setRound(shuffled(round))}><Shuffle size={15} aria-hidden="true" />Shuffle</button>
              )}
            </div>
          </header>

          <div
            ref={cardRef}
            className={styles.card}
            data-flashcard
            role="button"
            tabIndex={0}
            aria-pressed={isFlipped}
            onClick={() => setIsFlipped(v => !v)}
            onKeyDown={e => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                if (!e.repeat) setIsFlipped(v => !v);
              }
            }}
          >
            <div key={currentIdx} className={`${styles.inner} ${isFlipped ? styles.flipped : ''}`}>
              <div className={styles.front} aria-hidden={isFlipped}>
                <div className={styles.face}><StudyText text={card.question} /></div>
                <p className={styles.turn}>Turn the card to check</p>
              </div>
              <div className={styles.back} aria-hidden={!isFlipped}>
                <p className={styles.asked}><StudyText text={card.question} /></p>
                <div className={styles.face}><StudyText text={card.answer} /></div>
              </div>
            </div>
          </div>

          {/* The visible card is the button's name, so its text is read; the answer is announced on turning. */}
          <p className="sr-only" role="status">{isFlipped ? `Answer: ${card.answer}` : ''}</p>

          <div className={styles.rate}>
            {isFlipped ? (
              <>
                <Button size="lg" onClick={() => handleKnown(false)}>Still learning</Button>
                <Button size="lg" variant="primary" onClick={() => handleKnown(true)}>Got it</Button>
              </>
            ) : (
              <Button size="lg" wide onClick={() => { setIsFlipped(true); cardRef.current?.focus({ preventScroll: true }); }}>Show answer</Button>
            )}
          </div>
          <p className={styles.keys}>Space turns the card. Left arrow for still learning, right arrow for got it.</p>
        </div>
      )}

      {phase === 'results' && (
        <div className={styles.study}>
          <header>
            <h1 ref={resultsHeadingRef} tabIndex={-1} className={styles.score}>
              <Mark value={recall} colour={colour}>You knew {knownCount} of {round.length}</Mark>
            </h1>
            <p className={styles.scoreText}>
              {deckTopic}, in {duration(elapsed)}.{' '}
              {recall >= 0.8 ? 'This one is sticking.' : 'Another round will help the rest stick.'}
            </p>
          </header>
          <div className={styles.actions}>
            {missed.length > 0 && missed.length < cards.length && (
              <Button variant="primary" onClick={() => restart(missed)}>Practise the {missed.length === 1 ? 'one' : missed.length} you missed</Button>
            )}
            <Button variant={missed.length > 0 && missed.length < cards.length ? 'secondary' : 'primary'} onClick={() => restart(inOrder(cards))}>
              {wholeDeck ? 'Practise again' : 'Practise the whole deck'}
            </Button>
            <Button onClick={reset}>Back to decks</Button>
            <span className={styles.small} role="status">{recordState === 'pending' ? 'Saving your progress…' : recordState === 'done' ? 'Progress saved.' : ''}</span>
          </div>
          {activeSetId && recordState === 'failed' && (
            <Notice onRetry={() => void recordProgress(activeSetId, inDeckOrder(cardResults), cards.length)}>Your progress wasn’t saved.</Notice>
          )}
          {recordState === 'lost' && <Notice tone="warn">Some of these ratings weren’t saved. Check your connection before the next round.</Notice>}
          {!activeSetId && wholeDeck && (
            <Notice tone="warn" onRetry={handleSave} retrying={savingSet} retryLabel="Save deck">This deck isn’t saved, so this round doesn’t count yet.</Notice>
          )}
          {missed.length > 0 && (
            <section aria-labelledby="missed-title">
              <h2 id="missed-title" className={styles.sectionTitle}>Still learning</h2>
              <dl className={styles.missed}>
                {missed.map(i => (
                  <div key={i}>
                    <dt><StudyText text={cards[i].question} /></dt>
                    <dd><StudyText text={cards[i].answer} /></dd>
                  </div>
                ))}
              </dl>
            </section>
          )}
        </div>
      )}

      <Modal
        isOpen={!!viewing}
        onClose={() => setViewing(null)}
        title={viewing?.topic ?? ''}
        footer={<Button variant="primary" onClick={() => { if (viewing) handleStudySaved(viewing); setViewing(null); }}>Study this deck</Button>}
      >
        <dl className={styles.missed}>
          {viewing?.cards?.map((c, i) => (
            <div key={i}>
              <dt><StudyText text={c.question} /></dt>
              <dd><StudyText text={c.answer} /></dd>
            </div>
          ))}
        </dl>
      </Modal>
      <Modal
        isOpen={!!toDelete}
        onClose={() => setToDelete(null)}
        title="Delete deck?"
        busy={deleting}
        footer={
          <>
            <Button onClick={() => setToDelete(null)} disabled={deleting}>Cancel</Button>
            <Button variant="danger" onClick={confirmDelete} busy={deleting} disabled={deleting}>Delete</Button>
          </>
        }
      >
        <p>“{toDelete?.topic}” and its {toDelete?.cards?.length ?? 0} cards will be gone for good. What you learned from them still counts.</p>
      </Modal>
    </AppShell>
  );
}
