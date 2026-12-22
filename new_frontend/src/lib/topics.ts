import type { CourseCurriculum, CurriculumModule } from './api/types';

/**
 * A curriculum topic as a picker option (fits both ComboboxOption and MultiSelectOption):
 * `value` is the topic id, `group` its module heading.
 */
export interface TopicOption {
  value: string;
  label: string;
  group: string;
  description?: string;
}

/** Heading for a module in topic pickers, e.g. "Module 2: Kinematics". */
export function moduleHeading(m: Pick<CurriculumModule, 'module_no' | 'title'>): string {
  if (m.module_no == null) return m.title || 'Topics';
  return m.title ? `Module ${m.module_no}: ${m.title}` : `Module ${m.module_no}`;
}

/** Options for every topic of the approved curriculum, in module order. Empty when none is approved. */
export function curriculumTopicOptions(curriculum: CourseCurriculum | null | undefined): TopicOption[] {
  const out: TopicOption[] = [];
  for (const m of curriculum?.modules ?? []) {
    const group = moduleHeading(m);
    for (const t of m.topics ?? []) {
      const name = (t.topic_name || '').trim();
      if (!t.id || !name) continue;
      out.push({
        value: t.id,
        label: name,
        group,
        description: (t.subtopics || []).slice(0, 3).join(', ') || undefined,
      });
    }
  }
  return out;
}

/**
 * The curriculum topic a picker value stands for: the option with that id, or (for free text and
 * `?topic=` links, which carry names) the only option whose name matches case-insensitively.
 */
export function findTopicOption(value: string, options: TopicOption[]): TopicOption | undefined {
  const v = value.trim();
  if (!v) return undefined;
  const byId = options.find(o => o.value === v);
  if (byId) return byId;
  const byName = options.filter(o => o.label.toLowerCase() === v.toLowerCase());
  return byName.length === 1 ? byName[0] : undefined;
}
