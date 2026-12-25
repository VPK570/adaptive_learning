import type { RoadmapModule, RoadmapUnit, Step } from './api/types';

/** Where a student is on the roadmap (#226). The rules for the module to go on with are those of `app/goals.py`, so that
 *  the home screen and the roadmap name the same one. */

export const STEP_ORDER: Step[] = ['read', 'flashcards', 'quiz'];
export const isOver = (state: RoadmapUnit['steps'][Step]) => state === 'done' || state === 'skipped';
export const isFinished = (unit: RoadmapUnit) => STEP_ORDER.every(s => isOver(unit.steps[s]));
export const stepsOver = (unit: RoadmapUnit) => STEP_ORDER.filter(s => isOver(unit.steps[s])).length;
export const openStep = (unit: RoadmapUnit) => STEP_ORDER.find(s => unit.steps[s] === 'open');

export type UnitState = 'done' | 'skipped' | 'open' | 'locked';
export function unitState(unit: RoadmapUnit): UnitState {
  if (isFinished(unit)) return STEP_ORDER.some(s => unit.steps[s] === 'skipped') ? 'skipped' : 'done';
  return openStep(unit) ? 'open' : 'locked';
}

const unitsDone = (m: RoadmapModule) => m.units.length > 0 && m.units.every(isFinished);

/** units: units left, also ones faculty added after the test. test: only the test is left. waiting: it isn't published
 *  yet. done: every unit is finished and the test handed in, whatever its marks are. */
export type ModuleState = 'empty' | 'units' | 'test' | 'waiting' | 'done';
export function moduleState(m: RoadmapModule): ModuleState {
  if (!m.units.length) return 'empty';
  if (!unitsDone(m)) return 'units';
  if (m.test?.submitted_at) return 'done';
  return m.test?.state === 'open' || m.test?.state === 'in_progress' ? 'test' : 'waiting';
}

/** Steps finished over all units of some modules, out of 100. Halves go to the even number, as in Python: for one
 *  module this is the number the server gives it (`module_progress`). */
export function percentDone(modules: RoadmapModule[]): number {
  const units = modules.flatMap(m => m.units);
  const total = units.length * STEP_ORDER.length;
  if (!total) return 0;
  const hundredfold = 100 * units.reduce((n, u) => n + stepsOver(u), 0);
  const whole = Math.floor(hundredfold / total);
  const rest = 2 * (hundredfold % total);
  return rest > total || (rest === total && whole % 2 === 1) ? whole + 1 : whole;
}

export type Next =
  | { kind: 'step'; module: RoadmapModule; unit: RoadmapUnit; step: Step }
  | { kind: 'test'; module: RoadmapModule }
  | { kind: 'waiting'; module: RoadmapModule }
  | { kind: 'done' };

/** The time a unit was last worked on, in milliseconds; 0 for never. */
export const workedAt = (unit: RoadmapUnit) => (unit.last_at && Date.parse(unit.last_at)) || 0;

/**
 * What to do next: in the unit just worked on, else in the module last worked in, else in the first one with something
 * left. In a module that is the first unfinished unit, and its test once all are finished. null: there are no units.
 */
export function nextUp(modules: RoadmapModule[], justIn?: string | null): Next | null {
  const some = modules.filter(m => m.units.length);
  if (!some.length) return null;
  const home = some.find(m => m.units.some(u => u.id === justIn));
  const same = home?.units.find(u => u.id === justIn);
  const sameStep = same && openStep(same);
  if (home && same && sameStep) return { kind: 'step', module: home, unit: same, step: sameStep };

  const left = some.filter(m => ['units', 'test'].includes(moduleState(m)));
  const at = (m: RoadmapModule) => Math.max(...m.units.map(workedAt));
  const begun = left.filter(at);
  const current = left.find(m => m === home) ?? (begun.length ? begun.reduce((a, b) => (at(b) > at(a) ? b : a)) : left[0]);
  if (!current) {
    const waiting = some.find(m => moduleState(m) === 'waiting');
    return waiting ? { kind: 'waiting', module: waiting } : { kind: 'done' };
  }
  const unit = current.units.find(openStep);
  return unit ? { kind: 'step', module: current, unit, step: openStep(unit)! } : { kind: 'test', module: current };
}

/** What comes before a locked unit and isn't finished, in order. */
export const unitsBefore = (m: RoadmapModule, unit: RoadmapUnit) => m.units.slice(0, m.units.indexOf(unit)).filter(u => !isFinished(u));
