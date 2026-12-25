"use client";

import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Flame } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import BadgeIcon from '@/app/components/BadgeIcon';
import { ButtonLink, CoursePicker, Empty, Loading, Notice, PageHead, Segmented, Stroke } from '@/app/components/ui';
import { rewardsApi } from '@/lib/api/rewards';
import type { BadgeInfo, LeaderboardEntry } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { useCourseChoice, useCourses } from '@/lib/queries';
import styles from './Rewards.module.css';

const KIND_LABELS: Record<string, string> = {
  quiz_correct: 'Correct quiz answer',
  flashcard_review: 'Flashcard review',
  chat_question: 'Question to the tutor',
  step_finished: 'Finished a roadmap step',
  streak_bonus: 'Streak bonus',
};

const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short' });

/** Badges closest to being earned come first. */
const nearness = (b: BadgeInfo) => (b.progress ? b.progress.current / b.progress.target : 0);

function LeaderRow({ entry }: { entry: LeaderboardEntry }) {
  return (
    <li className={entry.is_me ? styles.me : undefined}>
      <span className={styles.rank}>{entry.rank}</span>
      <span className={styles.name}>{entry.display_name}{entry.is_me ? ' (you)' : ''}</span>
      <span className={styles.points}>{entry.xp.toLocaleString()} XP</span>
    </li>
  );
}

export default function RewardsPage() {
  const [period, setPeriod] = useState<'week' | 'all'>('week');
  const coursesQuery = useCourses();
  const courses = coursesQuery.data ?? [];
  const [courseCode, setCourse] = useCourseChoice(courses);

  const me = useQuery({
    queryKey: ['rewards', 'me', courseCode],
    queryFn: ({ signal }) => rewardsApi.me(courseCode, signal),
    enabled: !!courseCode,
    staleTime: 30_000,
    refetchOnWindowFocus: true,
  });
  const badges = useQuery({
    queryKey: ['rewards', 'badges', courseCode],
    queryFn: ({ signal }) => rewardsApi.badges(courseCode, signal),
    enabled: !!courseCode,
    staleTime: 30_000,
    refetchOnWindowFocus: true,
  });
  const board = useQuery({
    queryKey: ['rewards', 'leaderboard', courseCode, period],
    queryFn: ({ signal }) => rewardsApi.leaderboard(courseCode, period, signal),
    enabled: !!courseCode,
    staleTime: 30_000,
    refetchOnWindowFocus: true,
  });

  const m = me.data;
  const meInTop = board.data?.entries.some(e => e.is_me);

  return (
    <AppShell role="student" nav="rewards">
      <PageHead title="Rewards">XP, streaks and badges for the studying you already do. They never lock any content.</PageHead>

      {coursesQuery.isError ? (
        <Notice onRetry={() => coursesQuery.refetch()} retrying={coursesQuery.isFetching}>
          {getErrorMessage(coursesQuery.error, 'Couldn’t load your courses.')}
        </Notice>
      ) : coursesQuery.isSuccess && !courseCode ? (
        <Empty title="You aren’t enrolled in any courses yet">Rewards start once you join a course.</Empty>
      ) : (
        <>
          <CoursePicker courses={courses} value={courseCode} onChange={setCourse} />

          {me.isError ? (
            <Notice onRetry={() => me.refetch()} retrying={me.isFetching}>
              {getErrorMessage(me.error, 'Couldn’t load your XP and streak.')}
            </Notice>
          ) : !m ? (
            <Loading label="Loading your level" lines={3} />
          ) : (
            <section className={styles.standing} aria-label="Your level">
              <div className={styles.level}>
                <p className={styles.levelName}>Level {m.level}</p>
                <Stroke percent={m.progress * 100} label={`Progress to level ${m.level + 1}`} />
                <p className={styles.muted}>
                  {m.xp_total.toLocaleString()} XP so far, {(m.xp_for_next_level - m.xp_into_level).toLocaleString()} more to level {m.level + 1}.{' '}
                  {m.xp_today} of {m.daily_cap} XP earned today.
                </p>
              </div>
              <div className={styles.streak}>
                <Flame size={34} aria-hidden="true" className={m.active_today ? styles.lit : styles.unlit} />
                <div>
                  <p className={styles.streakName}>{m.streak_days > 0 ? `${m.streak_days}-day streak in this course` : 'No streak in this course yet'}</p>
                  <p className={styles.muted}>
                    {m.active_today ? 'You studied today.' : m.streak_days > 0 ? 'Study today to keep it going.' : 'Study today to start one.'}
                    {m.best_streak > 0 && ` Your best is ${m.best_streak} ${m.best_streak === 1 ? 'day' : 'days'}.`}
                  </p>
                </div>
              </div>
            </section>
          )}

          <div className={styles.columns}>
            <section aria-labelledby="badges-title">
              <h2 id="badges-title" className={styles.sectionTitle}>
                Badges{m && <span className={styles.muted}> {m.badges.length} of {m.badges_total}</span>}
              </h2>
              {badges.isPending ? (
                <Loading label="Loading badges" />
              ) : badges.isError ? (
                <Notice onRetry={() => badges.refetch()} retrying={badges.isFetching}>{getErrorMessage(badges.error, 'Couldn’t load badges.')}</Notice>
              ) : !badges.data.length ? (
                <Empty>No badges are set up for this course yet.</Empty>
              ) : (
                <ul className={styles.badges}>
                  {[...badges.data].sort((a, b) => Number(b.earned) - Number(a.earned) || nearness(b) - nearness(a)).map(b => (
                    <li key={b.code} className={b.earned ? styles.earned : undefined}>
                      <span className={styles.badgeIcon}><BadgeIcon icon={b.icon} size={24} /></span>
                      <div>
                        <p className={styles.badgeName}>{b.name}</p>
                        <p className={styles.muted}>
                          {b.description}
                          {b.earned ? ` Earned${b.earned_at ? ` ${day(b.earned_at)}` : ''}.` : ''}
                        </p>
                        {b.progress && (
                          <div className={styles.toGo}>
                            <progress value={b.progress.current} max={b.progress.target} aria-label={`Progress to ${b.name}`} />
                            <span className={styles.muted}>{b.progress.current} of {b.progress.target}{b.code === 'level_5' && ' XP'}</span>
                          </div>
                        )}
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <div className={styles.stack}>
              <section aria-labelledby="board-title">
                <div className={styles.boardHead}>
                  <h2 id="board-title" className={styles.sectionTitle}>Leaderboard</h2>
                  <Segmented
                    label="Leaderboard period"
                    options={[{ value: 'week', label: 'This week' }, { value: 'all', label: 'All time' }]}
                    value={period}
                    onChange={v => setPeriod(v)}
                  />
                </div>
                {board.isPending ? (
                  <Loading label="Loading leaderboard" />
                ) : board.isError ? (
                  <Notice onRetry={() => board.refetch()} retrying={board.isFetching}>{getErrorMessage(board.error, 'Couldn’t load the leaderboard.')}</Notice>
                ) : !board.data.entries.length ? (
                  <Empty action={<ButtonLink size="sm" href="/student/quiz">Take a quiz</ButtonLink>}>
                    No XP earned {period === 'week' ? 'this week' : 'yet'}. Be the first.
                  </Empty>
                ) : (
                  <ol className={styles.leaders}>
                    {board.data.entries.map((e, i) => <LeaderRow key={`${i}-${e.rank}-${e.display_name}`} entry={e} />)}
                    {!meInTop && board.data.me && (
                      <>
                        <li className={styles.gap} aria-hidden="true">…</li>
                        <LeaderRow entry={board.data.me} />
                      </>
                    )}
                  </ol>
                )}
              </section>

              {m && (
                <section aria-labelledby="recent-title">
                  <h2 id="recent-title" className={styles.sectionTitle}>Recent XP</h2>
                  {!m.recent_events.length ? (
                    <Empty>Answer quiz questions, review flashcards or ask the tutor to earn XP.</Empty>
                  ) : (
                    <ul className={styles.leaders}>
                      {m.recent_events.map((e, i) => (
                        <li key={i}>
                          <span className={styles.name}>{KIND_LABELS[e.kind] ?? e.kind}</span>
                          <span className={styles.muted}>{day(e.created_at)}</span>
                          <span className={styles.points}>+{e.points} XP</span>
                        </li>
                      ))}
                    </ul>
                  )}
                </section>
              )}
            </div>
          </div>
        </>
      )}
    </AppShell>
  );
}
