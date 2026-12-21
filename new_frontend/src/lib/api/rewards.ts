import { api } from './client';
import type { BadgeInfo, Leaderboard, RewardsMe } from './types';

export const rewardsApi = {
  me: (courseCode: string, signal?: AbortSignal) =>
    api.get<RewardsMe>('/rewards/me', { params: { course_code: courseCode }, signal }).then(r => r.data),
  badges: (courseCode: string, signal?: AbortSignal) =>
    api.get<{ course_code: string; badges: BadgeInfo[] }>('/rewards/badges', { params: { course_code: courseCode }, signal })
      .then(r => r.data.badges),
  leaderboard: (courseCode: string, period: 'week' | 'all', signal?: AbortSignal) =>
    api.get<Leaderboard>('/rewards/leaderboard', { params: { course_code: courseCode, period }, signal }).then(r => r.data),
};
