"use client";

import React, { useId, useState } from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { Flame, ChevronRight } from 'lucide-react';
import ProgressBar from './ProgressBar';
import BadgeIcon from './BadgeIcon';
import { rewardsApi } from '@/lib/api/rewards';
import { getErrorMessage } from '@/lib/errors';
import { courseOptionLabel, resolveCourse } from '@/lib/rewards';
import type { Course } from '@/lib/api/types';
import styles from './RewardsCard.module.css';

export default function RewardsCard({ courses }: { courses: Course[] }) {
  const selectId = useId();
  const [picked, setPicked] = useState('');
  const courseCode = resolveCourse(picked, courses);
  const { data, isLoading, error, refetch, isFetching } = useQuery({
    queryKey: ['rewards', 'me', courseCode],
    queryFn: ({ signal }) => rewardsApi.me(courseCode, signal),
    enabled: !!courseCode,
    staleTime: 30_000,
    refetchOnWindowFocus: true,
  });

  if (!courseCode) return null;

  const pageHref = `/student/rewards?course=${encodeURIComponent(courseCode)}`;
  const streak = data?.streak_days ?? 0;

  return (
    <section className={styles.card} aria-labelledby="rewards-card-title">
      <div className={styles.head}>
        <h2 id="rewards-card-title" className={styles.title}>Your rewards</h2>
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
      </div>

      {isLoading ? (
        <div className={styles.skeleton} aria-busy="true" aria-label="Loading rewards" />
      ) : error || !data ? (
        <div className={styles.errorBox} role="alert">
          <span>{getErrorMessage(error, "Couldn't load your rewards.")}</span>
          <button type="button" className={styles.retryBtn} onClick={() => refetch()} disabled={isFetching}>
            {isFetching ? 'Retrying…' : 'Try again'}
          </button>
        </div>
      ) : (
        <div className={styles.body}>
          <div className={styles.level}>
            <div className={styles.levelRow}>
              <span className={styles.levelLabel}>Level {data.level}</span>
              <span className={styles.xp}>{data.xp_total.toLocaleString()} XP</span>
            </div>
            <ProgressBar percent={Math.round(data.progress * 100)} showGradient />
            <span className={styles.muted}>
              {(data.xp_for_next_level - data.xp_into_level).toLocaleString()} XP to level {data.level + 1}
            </span>
          </div>

          <div className={styles.streak}>
            <Flame size={20} aria-hidden="true" className={data.active_today ? styles.flameOn : styles.flameOff} />
            <span className={styles.streakValue}>{streak}</span>
            <span className={styles.muted}>
              day streak
              {!data.active_today && streak > 0 ? ' · study today to keep it' : ''}
            </span>
          </div>

          <div className={styles.badges}>
            <span className={styles.muted}>{data.badges.length} of {data.badges_total} badges</span>
            {data.badges.length === 0 ? (
              <Link href="/student/quiz" className={styles.inlineLink}>Take a quiz to earn your first badge</Link>
            ) : (
              <div className={styles.badgeRow}>
                {data.badges.slice(0, 6).map(b => (
                  <span
                    key={b.code}
                    className={styles.badge}
                    role="img"
                    aria-label={b.name}
                    title={`${b.name}: ${b.description}`}
                  >
                    <BadgeIcon icon={b.icon} size={16} />
                  </span>
                ))}
              </div>
            )}
          </div>

          <Link href={pageHref} className={styles.link}>
            Badges &amp; leaderboard <ChevronRight size={16} aria-hidden="true" />
          </Link>
        </div>
      )}
    </section>
  );
}
