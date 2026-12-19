import type { NewBadge, RewardSummary } from '@/lib/api/types';

type Toast = (message: string, type?: 'success' | 'error' | 'info') => void;

/** Add up the reward summaries from several actions (e.g. every answer in a quiz). */
export function mergeRewards(a: RewardSummary | null | undefined, b: RewardSummary | null | undefined): RewardSummary | null {
  if (!a) return b ?? null;
  if (!b) return a;
  return {
    ...b,
    xp_awarded: a.xp_awarded + b.xp_awarded,
    new_badges: [...a.new_badges, ...b.new_badges],
    capped: a.capped || b.capped,
  };
}

export function announceBadges(showToast: Toast, badges: NewBadge[] | undefined) {
  (badges ?? []).forEach(b => showToast(`Badge earned: ${b.name}`, 'success'));
}

/** One quiet toast for XP, one per new badge. Nothing for 0 XP. */
export function announceRewards(showToast: Toast, summary: RewardSummary | null | undefined) {
  if (!summary) return;
  if (summary.xp_awarded > 0) {
    showToast(`+${summary.xp_awarded} XP · Level ${summary.level}`, 'info');
  }
  announceBadges(showToast, summary.new_badges);
}
