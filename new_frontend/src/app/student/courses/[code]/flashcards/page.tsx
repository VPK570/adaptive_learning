"use client";

import React, { use, useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'next/navigation';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import AppShell from '@/app/components/AppShell';
import { StudyText } from '@/app/components/Markdown';
import ReportItem from '@/app/components/ReportItem';
import SourceLink, { isReturning } from '@/app/components/SourceLink';
import StepReward from '@/app/components/StepReward';
import { useToast } from '@/app/components/ToastContext';
import { Button, ButtonLink, Empty, Loading, Mark, Notice, Stroke } from '@/app/components/ui';
import StudyCard from '@/app/student/flashcards/StudyCard';
import styles from '@/app/student/flashcards/Flashcards.module.css';
import { roadmapApi } from '@/lib/api/roadmap';
import type { UnitCards } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { markerFor } from '@/lib/markers';
import { roadmapHref, roadmapQuery, unitQuizHref, useCourses } from '@/lib/queries';
import { announceRewards, refreshRewards } from '@/lib/rewards';
import { duration } from '@/lib/study';
import { usePageTitle } from '@/lib/usePageTitle';
import { useStudyTime } from '@/lib/useStudyTime';
import Scoreboard from './Scoreboard';

const cards = (n: number) => `${n} ${n === 1 ? 'card' : 'cards'}`;

/**
 * The flashcards of a unit (?unit=), in two rounds (#203). The server keeps every rating and says what comes
 * next. After round 2 the page is the scoreboard (#204), also when it is opened again later.
 */
export default function UnitFlashcardsPage({ params }: { params: Promise<{ code: string }> }) {
  const { code } = use(params);
  const searchParams = useSearchParams();
  const unitId = searchParams.get('unit') ?? '';
  const exam = searchParams.get('exam');
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const courses = useCourses().data ?? [];
  const colour = markerFor(code, courses.map(c => c.course_code));
  const queryKey = ['unit-cards', code, unitId];
  const { data, error, isFetching, refetch } = useQuery({
    queryKey,
    queryFn: () => roadmapApi.cards(code, unitId),
    enabled: !!unitId,
    // Always from the server when the page opens, but never in the middle of a card.
    staleTime: 0,
    refetchOnWindowFocus: false,
    refetchInterval: q => (q.state.data?.status === 'making' ? 5000 : false),
  });
  const run = data?.status === 'ready' ? data : null;
  const position = run?.results.length ?? 0;
  const lapDone = !!run && position === run.cards.length;
  const board = run?.scoreboard;
  // Going over the wrong cards after round 2, as opposed to opening the scoreboard with that half done.
  const [redoing, setRedoing] = useState(false);
  const studying = !!run && !lapDone && (!board || redoing);
  /** The last card of round 2 was rated just now. */
  const [fresh, setFresh] = useState(false);

  usePageTitle(data ? `${data.unit.title} flashcards` : 'Flashcards');
  useStudyTime(run ? code : null, 'flashcards');

  // Which card is turned, so that the next one starts face-up. Faculty can change the one in front of the student.
  const card = run?.cards[position];
  const at = `${run?.lap} ${position} ${card?.item_id} ${card?.rev}`;
  const [changes, setChanges] = useState(0);
  const [turned, setTurned] = useState('');
  const heading = useRef<HTMLHeadingElement>(null);
  const returning = useRef(isReturning(searchParams));
  const resultsShown = !!run && !studying;
  useEffect(() => {
    if (!resultsShown) return;
    if (!returning.current) heading.current?.focus();
    returning.current = false;
  }, [resultsShown]);

  const show = (next: UnitCards) => {
    queryClient.setQueryData(queryKey, next);
    // Its steps, and the XP that every card adds.
    void queryClient.invalidateQueries({ queryKey: roadmapQuery(code).queryKey });
  };
  const rate = useMutation({
    mutationFn: (rating: { known: boolean; latency_ms: number }) => roadmapApi.rateCard(code, unitId, { lap: run!.lap, position, item_id: card!.item_id, rev: card!.rev, ...rating }),
    onSuccess: next => {
      if (next.lap === run!.lap && next.results.length === position) {
        setChanges(n => n + 1);
        showToast(next.cards.length > position ? 'Your faculty has just changed this card, so it’s asked again' : 'Your faculty has just taken that card out', 'info');
      }
      setFresh(next.finished && !next.redo);
      show(next);
      announceRewards(showToast, next.rewards && { ...next.rewards, xp_awarded: 0 }); // badges only: XP on every card is noise
      if (next.results.length === next.cards.length) void refreshRewards(queryClient);
    },
    onError: err => showToast(getErrorMessage(err, 'Couldn’t save that. Rate the card again.'), 'error'),
  });
  const next = useMutation({
    mutationFn: (redo: boolean) => roadmapApi.nextCards(code, unitId, run!.lap, redo),
    onSuccess: started => {
      setRedoing(started.redo);
      show(started);
    },
    onError: err => showToast(getErrorMessage(err, 'Couldn’t start the next cards'), 'error'),
  });

  const back = { href: roadmapHref(code, exam, unitId), label: 'Back to the roadmap' };
  const known = run?.results.filter(Boolean).length ?? 0;
  const own = board?.cards.filter(c => !c.from_unit) ?? [];
  const learned = own.filter(c => c.result !== 'wrong').length;
  const missed = run ? run.cards.filter((_, i) => run.results[i] === false) : [];
  const lapName = run ? `Round ${run.round}${run.redo ? ', wrong cards again' : ''}` : '';

  return (
    <AppShell role="student" nav="home" back={back}>
      {!unitId ? (
        <Empty title="Pick a unit on the roadmap first" action={<ButtonLink href={roadmapHref(code, exam)} variant="primary">Open the roadmap</ButtonLink>} />
      ) : error && !data ? (
        <Notice onRetry={() => refetch()} retrying={isFetching}>{getErrorMessage(error, 'Couldn’t load the flashcards.')}</Notice>
      ) : !data ? (
        <Loading label="Loading the flashcards" lines={6} />
      ) : !run ? (
        data.status === 'making'
          ? <Empty title="The flashcards are being made">This takes a few minutes. They open here as soon as they’re ready.</Empty>
          : <Empty title="The flashcards aren’t ready">Something went wrong while making them. Your faculty can see this and make them again.</Empty>
      ) : studying ? (
        <div className={styles.study}>
          <header className={styles.studyHead}>
            <h1 className={styles.studyTopic}>{run.unit.title}</h1>
            <Stroke percent={(position / run.cards.length) * 100} label="Cards rated" colour={colour} />
            <p className={styles.small}>{lapName}. Card {position + 1} of {run.cards.length}</p>
          </header>
          <StudyCard key={`${run.lap} ${changes}`} card={run.cards[position]} index={position} flipped={turned === at} busy={rate.isPending}
            onFlip={flipped => setTurned(flipped ? at : '')} onRate={(good, ms) => { if (!rate.isPending) rate.mutate({ known: good, latency_ms: ms }); }} />
          <div><ReportItem key={card!.item_id} course={code} itemId={card!.item_id} kind="card" onFixed={() => { setChanges(n => n + 1); void refetch(); }} /></div>
        </div>
      ) : (
        <div className={styles.study}>
          <header>
            <h1 ref={heading} tabIndex={-1} className={styles.score}>
              {board
                ? <Mark value={own.length ? learned / own.length : 0} colour={colour}>You know {learned} of {own.length}</Mark>
                : <Mark value={known / run.cards.length} colour={colour}>You knew {known} of {run.cards.length}</Mark>}
            </h1>
            <p className={styles.scoreText}>
              {board
                ? `${run.unit.title}, after ${own.some(c => c.rounds.length > 1) ? 'both rounds' : 'one round'}, in ${duration(Math.round(board.ms / 1000))}.`
                : `${run.unit.title}, ${lapName.toLowerCase()}. ${run.round_2 ? `Round 2 has ${[run.round_2.wrong && `the ${cards(run.round_2.wrong)} you got wrong in round 1`, run.round_2.new && `${run.round_2.new} new ${run.round_2.new === 1 ? 'one' : 'ones'}`].filter(Boolean).join(' and ')}.` : ''}`}
              {board && run.redo && lapDone && ` You went over ${cards(run.cards.length)} again and got ${known} right.`}
            </p>
          </header>
          <div className={styles.actions}>
            {run.round_2
              ? <Button variant="primary" busy={next.isPending} disabled={next.isPending} onClick={() => next.mutate(false)}>Start round 2</Button>
              : <ButtonLink variant="primary" href={unitQuizHref(code, unitId, exam)}>Take the quiz</ButtonLink>}
            {run.wrong > 0 && <Button disabled={next.isPending} onClick={() => next.mutate(true)}>Redo the {cards(run.wrong)} you got wrong</Button>}
            {!lapDone && <Button onClick={() => setRedoing(true)}>Go on with your wrong cards</Button>}
          </div>
          {run.step_reward && <StepReward reward={run.step_reward} />}
          {board && <Scoreboard board={board} course={code} colour={colour} fresh={fresh} />}
          {!board && missed.length > 0 && (
            <section aria-labelledby="missed-title">
              <h2 id="missed-title" className={styles.sectionTitle}>Still learning</h2>
              <dl className={styles.missed}>
                {missed.map((card, i) => (
                  <div key={i}>
                    <dt><StudyText text={card.question} /></dt>
                    <dd><StudyText text={card.answer} /></dd>
                    <dd><SourceLink course={code} source={card.source} id={`lap-${run.lap}-${i}`} about={card.question} /></dd>
                  </div>
                ))}
              </dl>
            </section>
          )}
        </div>
      )}
    </AppShell>
  );
}
