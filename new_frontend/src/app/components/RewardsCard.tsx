"use client";

import React, { useState } from 'react';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { Flame, ChevronRight } from 'lucide-react';
import ProgressBar from './ProgressBar';
import BadgeIcon from './BadgeIcon';
import { rewardsApi } from '@/lib/api/rewards';
import type { Course } from '@/lib/api/types';
import styles from './RewardsCard.module.css';

export default function RewardsCard({ courses }: { courses: Course[] }) {
  const [picked, setPicked] = useState('');
  const courseCode = picked || courses[0]?.course_code || '';
  const { data, isLoading, error } = useQuery({
    queryKey: ['rewards', 'me', courseCode],
    queryFn: ({ signal }) => rewardsApi.me(courseCode, signal),
    enabled: !!courseCode,
    staleTime: 30_000,
  });

  if (!courseCode) return null;

  return (
    <section className={styles.card} aria-labelledby="rewards-card-title">
      <div className={styles.head}>
        <h2 id="rewards-card-title" className={styles.title}>Your rewards</h2>
        {courses.length > 1 && (
          <select
            className={styles.select}
            value={courseCode}
            onChange={e => setPicked(e.target.value)}
            aria-label="Course for rewards"
          >
            {courses.map(c => <option key={c.course_code} value={c.course_code}>{c.course_code}</option>)}
          </select>
        )}
      </div>

      {isLoading ? (
        <div className={styles.skeleton} />
      ) : error || !data ? (
        <p className={styles.muted}>Rewards aren&apos;t available right now.</p>
      ) : (
        <div className={styles.body}>
          <div className={styles.level}>
            <div className={styles.levelRow}>
              <span className={styles.levelLabel}>Level {data.level}</span>
              <span className={styles.xp}>{data.xp_total.toLocaleString()} XP</span>
            </div>
            <ProgressBar percent={Math.round(data.progress * 100)} showGradient />
            <span className={styles.muted}>
              {data.xp_for_next_level - data.xp_into_level} XP to level {data.level + 1}
            </span>
          </div>

          <div className={styles.streak}>
            <Flame size={20} aria-hidden="true" className={data.active_today ? styles.flameOn : styles.flameOff} />
            <span className={styles.streakValue}>{data.streak_days}</span>
            <span className={styles.muted}>day streak</span>
          </div>

          <div className={styles.badges}>
            <span className={styles.muted}>{data.badges.length} of {data.badges_total} badges</span>
            <div className={styles.badgeRow}>
              {data.badges.slice(0, 6).map(b => (
                <span key={b.code} className={styles.badge} title={`${b.name}: ${b.description}`}>
                  <BadgeIcon icon={b.icon} size={16} />
                </span>
              ))}
            </div>
          </div>

          <Link href="/student/rewards" className={styles.link}>
            Badges &amp; leaderboard <ChevronRight size={16} aria-hidden="true" />
          </Link>
        </div>
      )}
    </section>
  );
}
