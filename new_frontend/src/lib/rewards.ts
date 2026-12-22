import type { NewBadge, RewardSummary } from '@/lib/api/types';

type Toast = (message: string, type?: 'success' | 'error' | 'info') => void;

/** Add up the reward summaries from several actions (e.g. every card in a study run). */
export function mergeRewards(a: RewardSummary | null | undefined, b: RewardSummary | null | undefined): RewardSummary | null {
  if (!a) return b ?? null;
  if (!b) return a;
  return {
    ...b,
    xp_awarded: a.xp_awarded + b.xp_awarded,
    new_badges: [...a.new_badges, ...b.new_badges],
    capped: a.capped || b.capped,
    duplicate: a.duplicate && b.duplicate,
  };
}

function badgeText(badges: NewBadge[] | undefined): string {
  const names = (badges ?? []).map(b => b.name);
  if (!names.length) return '';
  return `${names.length > 1 ? 'Badges' : 'Badge'} earned: ${names.join(', ')}`;
}

/** Short text for XP and new badges, or '' when there is nothing to say (0 XP is never announced). */
export function rewardsText(summary: RewardSummary | null | undefined): string {
  if (!summary) return '';
  const parts: string[] = [];
  if (summary.xp_awarded > 0) parts.push(`+${summary.xp_awarded} XP · Level ${summary.level}`);
  const badges = badgeText(summary.new_badges);
  if (badges) parts.push(badges);
  return parts.join(' · ');
}

/** The toast shows one message at a time, so XP and badges go out together. */
export function announceRewards(showToast: Toast, summary: RewardSummary | null | undefined) {
  const text = rewardsText(summary);
  if (text) showToast(text, 'success');
}

export function announceBadges(showToast: Toast, badges: NewBadge[] | undefined) {
  const text = badgeText(badges);
  if (text) showToast(text, 'success');
}

type Invalidator = { invalidateQueries: (filters: { queryKey: readonly unknown[] }) => Promise<unknown> };

/**
 * Refetch everything that shows XP, streaks or progress after the student earns
 * rewards (quiz answer, flashcard review, tutor question). Pass the client from
 * `useQueryClient()`. Fire-and-forget: callers don't need to await it.
 */
export function refreshRewards(queryClient: Invalidator) {
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: ['rewards'] }),
    queryClient.invalidateQueries({ queryKey: ['my-stats'] }),
    queryClient.invalidateQueries({ queryKey: ['analytics'] }),
  ]);
}

/** The label every course picker on the rewards screens uses: "CS101 · Data Structures". */
export function courseOptionLabel(course: { course_code: string; course_name?: string | null }) {
  return course.course_name ? `${course.course_code} · ${course.course_name}` : course.course_code;
}

/**
 * Keep a remembered course choice only if the student is still enrolled in it;
 * otherwise fall back to the first course.
 */
export function resolveCourse(picked: string, courses: { course_code: string }[]) {
  if (picked && courses.some(c => c.course_code === picked)) return picked;
  return courses[0]?.course_code ?? '';
}
