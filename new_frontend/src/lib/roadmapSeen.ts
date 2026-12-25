import type { Roadmap, RoadmapUnit, Step } from './api/types';
import { isFinished, isOver, moduleState, STEP_ORDER, workedAt } from './roadmapNext';

/**
 * What a student has already seen on a roadmap (#226), so that progress is celebrated once and not at every visit.
 * It is kept in this browser, per account and course. Without it (a first visit, a new device, blocked storage) nothing
 * is played: the page just shows how things are.
 */
export interface Seen {
  /** `topics`: a unit whose topics were changed by faculty may have got its progress from another one.
   *  `steps`: per step d(one), s(kipped) or - . */
  units: Record<string, { topics: string; steps: string }>;
  /** Modules whose test is handed in. */
  tests: number[];
  /** Modules that have been finished once. */
  finished: number[];
}

/** What changed since the last look; one thing, however much was done elsewhere in the meantime. */
export interface Moment {
  /** The unit worked on last, its steps that are new, and whether that finished it. */
  unit?: { id: string; module: number; steps: Step[]; finished: boolean; /** The stop that opened after it. */ opened: string | 'test' | null };
  /** The module that is finished now. */
  module?: number;
}

const topicsOf = (u: RoadmapUnit) => u.topics.join('\n');
const stepsOf = (u: RoadmapUnit) => STEP_ORDER.map(s => ({ done: 'd', skipped: 's', open: '-', locked: '-' })[u.steps[s]]).join('');
const union = (a: number[], b: number[]) => [...new Set([...a, ...b])];

/** What to remember now. Progress never goes back, so an older copy of the roadmap doesn't undo what was seen. */
export function remember(before: Seen | null, { modules }: Roadmap): Seen {
  const units: Seen['units'] = {};
  for (const u of modules.flatMap(m => m.units)) {
    const old = before?.units[u.id];
    const [topics, now] = [topicsOf(u), stepsOf(u)];
    const steps = old?.topics === topics ? [...now].map((c, i) => ('-sd'.indexOf(old.steps[i]) > '-sd'.indexOf(c) ? old.steps[i] : c)).join('') : now;
    units[u.id] = { topics, steps };
  }
  return {
    units,
    tests: union(before?.tests ?? [], modules.filter(m => m.test?.submitted_at).map(m => m.module_no)),
    finished: union(before?.finished ?? [], modules.filter(m => moduleState(m) === 'done').map(m => m.module_no)),
  };
}

/** What the student has done since `before`. Units that faculty added, merged or changed don't count. */
export function changes(before: Seen | null, { modules }: Roadmap): Moment | null {
  if (!before) return null;
  const worked = modules.flatMap(module => module.units.flatMap((unit, i) => {
    const old = before.units[unit.id];
    if (!old || old.topics !== topicsOf(unit)) return [];
    const steps = STEP_ORDER.filter((s, n) => isOver(unit.steps[s]) && '-sd'.indexOf(stepsOf(unit)[n]) > '-sd'.indexOf(old.steps[n]));
    return steps.length ? [{ module, unit, i, steps, finished: isFinished(unit) && old.steps.includes('-') }] : [];
  }));

  const stamped = modules.find(m => moduleState(m) === 'done' && !before.finished.includes(m.module_no)
    && (!before.tests.includes(m.module_no) || worked.some(w => w.module === m)));
  const last = (stamped ? worked.filter(w => w.module === stamped) : worked).reduce<(typeof worked)[number] | null>(
    (a, b) => (a && workedAt(a.unit) > workedAt(b.unit) ? a : b), null);
  if (!last) return stamped ? { module: stamped.module_no } : null;

  const { module, unit, i, steps, finished } = last;
  const following = module.units[i + 1];
  const opened = !finished ? null
    : following ? (stepsOf(following) === '---' && following.steps.read === 'open' ? following.id : null)
    : module.units.every(isFinished) && !module.test?.submitted_at ? 'test' : null;
  return { unit: { id: unit.id, module: module.module_no, steps, finished, opened }, module: stamped?.module_no };
}

// ── Keeping it ──

/** For as long as the app is open, where storage is blocked or full. */
const memory = new Map<string, string>();

export function load<T>(key: string, isValid: (value: any) => boolean): T | null {
  let text: string | null = null;
  try { text = localStorage.getItem(key); } catch { /* blocked */ }
  try {
    const value = JSON.parse(text ?? memory.get(key) ?? 'null');
    return value && isValid(value) ? value : null;
  } catch { return null; }
}

export function keep(key: string, value: unknown) {
  const text = JSON.stringify(value);
  memory.set(key, text);
  try { localStorage.setItem(key, text); } catch {
    // Full: what is stored is out of date now, and would play the same again at every visit.
    try { localStorage.removeItem(key); } catch { /* blocked */ }
  }
}

const isSeen = (v: any) => !!v.units && typeof v.units === 'object' && Array.isArray(v.tests) && Array.isArray(v.finished)
  && Object.values<any>(v.units).every(u => typeof u?.topics === 'string' && typeof u?.steps === 'string');

export const loadSeen = (key: string) => load<Seen>(key, isSeen);
export const seenKey = (email: string, course: string) => `roadmap-seen:${email}:${course}`;
