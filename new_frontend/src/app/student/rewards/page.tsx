"use client";

import React, { Suspense, useId, useState } from 'react';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useQuery } from '@tanstack/react-query';
import { ChevronRight, Flame, Trophy } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import ProgressBar from '@/app/components/ProgressBar';
import BadgeIcon from '@/app/components/BadgeIcon';
import { coursesApi } from '@/lib/api/courses';
import { rewardsApi } from '@/lib/api/rewards';
import { getErrorMessage } from '@/lib/errors';
import { courseOptionLabel, resolveCourse } from '@/lib/rewards';
import type { LeaderboardEntry } from '@/lib/api/types';
import styles from './Rewards.module.css';

const KIND_LABELS: Record<string, string> = {
  quiz_correct: 'Correct quiz answer',
  flashcard_review: 'Flashcard review',
  chat_question: 'Question to the tutor',
  streak_bonus: 'Streak bonus',
};

function LeaderRow({ entry }: { entry: LeaderboardEntry }) {
  return (
    <li className={`${styles.leaderRow} ${entry.is_me ? styles.me : ''}`}>
      <span className={styles.rank}>{entry.rank}</span>
      <span className={styles.name}>{entry.display_name}{entry.is_me ? ' (you)' : ''}</span>
      <span className={styles.points}>{entry.xp.toLocaleString()} XP</span>
    </li>
  );
}

function ErrorBox({ error, fallback, onRetry, retrying }: {
  error: unknown;
  fallback: string;
  onRetry: () => void;
  retrying: boolean;
}) {
  return (
    <div className={styles.errorBox} role="alert">
      <span>{getErrorMessage(error, fallback)}</span>
      <button type="button" className={styles.retryBtn} onClick={onRetry} disabled={retrying}>
        {retrying ? 'Retrying…' : 'Try again'}
      </button>
    </div>
  );
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

export default function RewardsPage() {
  // useSearchParams needs a Suspense boundary so the rest of the route can prerender.
  return (
    <Suspense fallback={null}>
      <RewardsContent />
    </Suspense>
  );
}

function RewardsContent() {
  const selectId = useId();
  const courseParam = useSearchParams().get('course') || '';
  const [picked, setPicked] = useState('');
  const [period, setPeriod] = useState<'week' | 'all'>('week');

  const coursesQuery = useQuery({
    queryKey: ['courses'],
    queryFn: ({ signal }) => coursesApi.list(signal),
    staleTime: 30_000,
  });
  const courses = coursesQuery.data ?? [];
  const courseCode = resolveCourse(picked || courseParam, courses);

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
    <AppShell navRole="student" activeNavKey="rewards" topBarVariant="search">
      <div className={styles.container}>
        <header className={styles.header}>
          <div>
            <h1 className={styles.pageTitle}>Rewards</h1>
            <p className={styles.pageSubtitle}>
              XP, streaks and badges for the studying you already do. They never lock any content.
            </p>
          </div>
          {courses.length > 0 && (
            <div className={styles.picker}>
              <label htmlFor={selectId} className={styles.pickerLabel}>Course</label>
              <select
                id={selectId}
                className={styles.select}
                value={courseCode}
                onChange={e => setPicked(e.target.value)}
                disabled={courses.length < 2}
              >
                {courses.map(c => (
                  <option key={c.course_code} value={c.course_code}>{courseOptionLabel(c)}</option>
                ))}
              </select>
            </div>
          )}
        </header>

        {coursesQuery.isError ? (
          <ErrorBox
            error={coursesQuery.error}
            fallback="Couldn't load your courses."
            onRetry={() => coursesQuery.refetch()}
            retrying={coursesQuery.isFetching}
          />
        ) : coursesQuery.isSuccess && !courseCode ? (
          <div className={styles.emptyBox}>
            <p className={styles.muted}>
              You aren&apos;t enrolled in any courses yet. Rewards start once you join a course.
            </p>
            <Link href="/student/dashboard" className={styles.actionLink}>
              Go to dashboard <ChevronRight size={16} aria-hidden="true" />
            </Link>
          </div>
        ) : (
          <>
            {me.isError && (
              <ErrorBox
                error={me.error}
                fallback="Couldn't load your XP and streak."
                onRetry={() => me.refetch()}
                retrying={me.isFetching}
              />
            )}
            <section className={styles.summary} aria-busy={me.isLoading}>
              <div className={styles.panel}>
                <span className={styles.panelLabel}>Level</span>
                <span className={styles.bigValue}>{m ? m.level : '—'}</span>
                <ProgressBar percent={m ? Math.round(m.progress * 100) : 0} showGradient />
                <span className={styles.muted}>
                  {m ? `${m.xp_total.toLocaleString()} XP · ${m.xp_for_next_level - m.xp_into_level} to level ${m.level + 1}` : ' '}
                </span>
              </div>
              <div className={styles.panel}>
                <span className={styles.panelLabel}>Streak</span>
                <span className={styles.bigValue}>
                  <Flame size={28} aria-hidden="true" className={m?.active_today ? styles.flameOn : styles.flameOff} />
                  {m ? m.streak_days : '—'}
                </span>
                <span className={styles.muted}>
                  {m ? (m.active_today ? 'You studied today.' : 'Study today to keep it going.') : ' '}
                  {m && m.best_streak > 0 ? ` Best: ${plural(m.best_streak, 'day')}.` : ''}
                </span>
              </div>
              <div className={styles.panel}>
                <span className={styles.panelLabel}>Today</span>
                <span className={styles.bigValue}>{m ? m.xp_today : '—'}</span>
                <span className={styles.muted}>{m ? `of ${m.daily_cap} XP you can earn today` : ' '}</span>
              </div>
            </section>

            <div className={styles.columns}>
              <section className={styles.section} aria-labelledby="badges-title">
                <h2 id="badges-title" className={styles.sectionTitle}>Badges</h2>
                {badges.isLoading ? (
                  <div className={styles.skeleton} aria-busy="true" aria-label="Loading badges" />
                ) : badges.isError ? (
                  <ErrorBox
                    error={badges.error}
                    fallback="Couldn't load badges."
                    onRetry={() => badges.refetch()}
                    retrying={badges.isFetching}
                  />
                ) : !badges.data?.length ? (
                  <p className={styles.muted}>No badges are set up for this course yet.</p>
                ) : (
                  <ul className={styles.badgeGrid}>
                    {(badges.data ?? []).map(b => (
                      <li key={b.code} className={`${styles.badge} ${b.earned ? styles.earned : styles.locked}`}>
                        <span className={styles.badgeIcon}><BadgeIcon icon={b.icon} /></span>
                        <span className={styles.badgeName}>{b.name}</span>
                        <span className={styles.badgeDesc}>{b.description}</span>
                        {b.earned && b.earned_at && (
                          <span className={styles.badgeDate}>{new Date(b.earned_at).toLocaleDateString()}</span>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </section>

              <section className={styles.section} aria-labelledby="board-title">
                <div className={styles.boardHead}>
                  <h2 id="board-title" className={styles.sectionTitle}>Leaderboard</h2>
                  <div className={styles.tabs} role="group" aria-label="Leaderboard period">
                    {(['week', 'all'] as const).map(p => (
                      <button
                        key={p}
                        type="button"
                        aria-pressed={period === p}
                        className={`${styles.tab} ${period === p ? styles.tabActive : ''}`}
                        onClick={() => setPeriod(p)}
                      >
                        {p === 'week' ? 'This week' : 'All time'}
                      </button>
                    ))}
                  </div>
                </div>
                {board.isLoading ? (
                  <div className={styles.skeleton} aria-busy="true" aria-label="Loading leaderboard" />
                ) : board.isError ? (
                  <ErrorBox
                    error={board.error}
                    fallback="Couldn't load the leaderboard."
                    onRetry={() => board.refetch()}
                    retrying={board.isFetching}
                  />
                ) : !board.data?.entries.length ? (
                  <div className={styles.emptyBox}>
                    <p className={styles.empty}>
                      <Trophy size={20} aria-hidden="true" />
                      <span>No XP earned {period === 'week' ? 'this week' : 'yet'}. Be the first.</span>
                    </p>
                    <Link href="/student/quiz" className={styles.actionLink}>
                      Take a quiz <ChevronRight size={16} aria-hidden="true" />
                    </Link>
                  </div>
                ) : (
                  <ol className={styles.leaderList}>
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
            </div>

            <section className={styles.section} aria-labelledby="recent-title">
              <h2 id="recent-title" className={styles.sectionTitle}>Recent XP</h2>
              {me.isLoading ? (
                <div className={styles.skeleton} aria-busy="true" aria-label="Loading recent XP" />
              ) : me.isError ? (
                <p className={styles.muted}>Recent XP will show here once your rewards load.</p>
              ) : !m?.recent_events.length ? (
                <div className={styles.emptyBox}>
                  <p className={styles.muted}>Answer quiz questions, review flashcards or ask the tutor to earn XP.</p>
                  <Link href="/student/quiz" className={styles.actionLink}>
                    Take a quiz <ChevronRight size={16} aria-hidden="true" />
                  </Link>
                </div>
              ) : (
                <ul className={styles.recent}>
                  {m.recent_events.map((e, i) => (
                    <li key={i} className={styles.recentRow}>
                      <span>{KIND_LABELS[e.kind] ?? e.kind}</span>
                      <span className={styles.points}>+{e.points} XP</span>
                      <span className={styles.muted}>{new Date(e.created_at).toLocaleString()}</span>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </>
        )}
      </div>
    </AppShell>
  );
}
