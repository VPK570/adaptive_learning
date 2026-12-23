import type { ComboboxOption } from '@/app/components/Combobox';
import type { StructuredTopic } from './api/types';

/** Bloom's levels: how demanding a question is. */
export const BLOOM_LEVELS = [
  { value: 1, label: 'Remember' },
  { value: 2, label: 'Understand' },
  { value: 3, label: 'Apply' },
  { value: 4, label: 'Analyze' },
  { value: 5, label: 'Evaluate' },
  { value: 6, label: 'Create' },
];

export const bloomName = (level?: number | null) => BLOOM_LEVELS.find(b => b.value === level)?.label;

/** Must match the backend limit (backend/app/validation.py MAX_TOPIC_LENGTH). */
export const MAX_TOPIC_LENGTH = 100;

export function topicOptions(topics: StructuredTopic[]): ComboboxOption[] {
  return [...topics]
    .sort((a, b) => (a.order_index ?? 0) - (b.order_index ?? 0))
    .map(t => ({
      value: t.topic_name,
      description: [t.module_no != null && `Module ${t.module_no}`, (t.subtopics || []).slice(0, 3).join(', ')].filter(Boolean).join(': ') || undefined,
    }));
}

/** "1 min 05 s", or "42 s" under a minute. */
export function duration(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return m ? `${m} min ${String(s).padStart(2, '0')} s` : `${s} s`;
}

/** Today, Yesterday, or a short date. */
export function friendlyDate(iso?: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const start = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((start(new Date()) - start(d)) / 86_400_000);
  if (days === 0) return 'Today';
  if (days === 1) return 'Yesterday';
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', ...(d.getFullYear() !== new Date().getFullYear() && { year: 'numeric' }) });
}

/** Open the course's tutor with a question already typed. */
export const askHref = (course: string, question: string) =>
  `/student/courses/${encodeURIComponent(course)}?ask=${encodeURIComponent(question.slice(0, 1000))}`;
