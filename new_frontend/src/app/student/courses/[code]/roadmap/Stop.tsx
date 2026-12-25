import React from 'react';
import type { RoadmapModule, RoadmapUnit, StudentTestState, TestProgress } from '@/lib/api/types';
import { doodleFor } from '@/lib/doodles';
import { openStep, STEP_ORDER, stepsOver, unitState, type UnitState } from '@/lib/roadmapNext';
import { RING } from '@/lib/roadmapPath';
import type { Moment } from '@/lib/roadmapSeen';
import Doodle from './Doodle';
import styles from './Roadmap.module.css';

const cx = (...parts: (string | false | null | undefined)[]) => parts.filter(Boolean).join(' ');

export const stopId = (key: string) => `stop-${key}`;
export const testKey = (moduleNo: number) => `test:${moduleNo}`;

/** When each part of a moment starts, in milliseconds: the ring fills, the line runs on, the next stop opens. */
const PART = 380;
export function timing(unit: Moment['unit']) {
  const full = 150 + (unit?.steps.length ?? 0) * PART;
  const line = full + 250;
  return { full, line, arrive: line + 750, stamp: unit?.finished ? line + 900 : 350 };
}
const at = (ms: number) => ({ '--at': `${ms}ms` }) as React.CSSProperties;

const LOCK = 'M37 47C36.500 54 36.800 61 37 67C45 67.800 55 67.500 63 67C63.500 60 63.300 53 63 47C54 46.300 45 46.500 37 47ZM42 46C41 38 43 32 50 32C57 32 59 38 58 46M50 55V60';
const STEP_NAME = { read: 'Reading', flashcards: 'Flashcards', quiz: 'Quiz' };

export function stateLine(unit: RoadmapUnit): string {
  const state = unitState(unit);
  if (state === 'done') return 'Done';
  if (state === 'skipped') return 'Skipped: you already knew this';
  if (state === 'locked') return 'Locked';
  const over = stepsOver(unit);
  return over ? `${STEP_NAME[openStep(unit)!]} next, ${over} of 3 steps done` : 'Ready to start';
}

/** The round stop itself: a ring with a part per step, and what state the unit is in as a drawing. */
function Face({ unit, state, number, moment, opensAt }: { unit: RoadmapUnit; state: UnitState; number: number; moment?: Moment['unit']; /** It is only just opening. */ opensAt?: number }) {
  const { full } = timing(moment);
  const fresh = moment?.steps ?? [];
  const digits = <text className={cx(styles.number, opensAt && styles.appear)} style={opensAt ? at(opensAt) : undefined} x="50" y="52">{number}</text>;
  return (
    <svg viewBox="0 0 100 100" aria-hidden="true">
      <circle className={styles.disc} cx="50" cy="50" r="33" />
      {STEP_ORDER.map((step, i) => {
        const now = unit.steps[step];
        const over = now === 'done' || now === 'skipped';
        const n = fresh.indexOf(step);
        return (
          <React.Fragment key={step}>
            {(!over || n >= 0) && <path className={cx(styles.part, state === 'locked' && styles.partLocked)} d={RING[i]} />}
            {over && (
              // A skipped part is dashed, so it can't be drawn with a dash: it is uncovered.
              <path className={cx(styles.partOver, now === 'skipped' && styles.partSkipped, n >= 0 && (now === 'skipped' ? styles.appear : styles.draw))}
                data-part={now} style={n >= 0 ? at(150 + n * PART) : undefined} d={RING[i]} pathLength={now === 'done' ? 1 : undefined} />
            )}
          </React.Fragment>
        );
      })}
      {/* What was there before is seen until the tick covers it. */}
      {moment?.finished && state === 'done' && digits}
      {state === 'done' ? (
        <g className={moment?.finished ? styles.land : undefined} style={moment?.finished ? at(full) : undefined}>
          <path className={styles.rubbed} d="M50 17.500C68 17 83 32 82.500 50C82.500 68 68 83 50 82.500C32 83 17 68 17.500 50C17 32 32 17.500 50 17.500Z" />
          <path className={styles.grain} d="M26 38L42 23M22 54L56 21M27 66L70 26M35 75L78 36M49 79L80 52" />
          <path className={styles.tick} d="M34 51C39 55 42.500 60 45 66C50 53 57 42 67 34" />
        </g>
      ) : state === 'skipped' ? (
        <path className={cx(styles.glyph, moment?.finished && styles.land)} style={moment?.finished ? at(full) : undefined} d="M34 34C40 39 45 44 50 50C45 56 40 61 34 66M51 34C57 39 62 44 67 50C62 56 57 61 51 66" />
      ) : state === 'locked' ? <path className={styles.lock} d={LOCK} />
        : digits}
      {opensAt && <path className={cx(styles.lock, styles.unlocks)} style={at(opensAt)} d={LOCK} />}
    </svg>
  );
}

/** One unit on the board (#226). The whole of it, drawing and name, is one button that opens its card. */
export function UnitStop({ unit, number, here, moment, onOpen, children }: {
  unit: RoadmapUnit;
  number: number;
  here: boolean;
  moment: Moment | null;
  onOpen: () => void;
  /** What finishing its step has earned. */
  children?: React.ReactNode;
}) {
  const state = unitState(unit);
  const mine = moment?.unit?.id === unit.id ? moment.unit : undefined;
  const opensAt = moment?.unit?.opened === unit.id ? timing(moment.unit).arrive : undefined;
  const line = stateLine(unit);
  const doodle = doodleFor(unit.title, unit.topics);
  return (
    <li className={cx(styles.stop, styles[state], here && styles.here)} data-state={state}>
      <h3 className={cx(opensAt && styles.opens)} style={opensAt ? at(opensAt) : undefined}>
        <button type="button" aria-label={`Unit ${number}: ${unit.title}. ${here ? 'You are here. ' : ''}${line}`} id={stopId(unit.id)} data-stop={unit.id} className={styles.hit} aria-haspopup="dialog" aria-current={here ? 'step' : undefined} onClick={onOpen}>
          <span className={styles.face} data-spot>
            {here && <span className={styles.pulse} />}
            <Face unit={unit} state={state} number={number} moment={mine} opensAt={opensAt} />
          </span>
          <span className={styles.label}>
            {here && <span className={cx(styles.hereTag, opensAt && styles.appear)}>You are here</span>}
            <span className={styles.title}>{unit.title}</span>
            <span className={styles.state}>{line}</span>
          </span>
        </button>
      </h3>
      {doodle && <Doodle name={doodle} className={styles.margin} />}
      {children}
    </li>
  );
}

const LOCKED = 'Locked. Finish every unit of this module first.';
export const TEST: Record<TestProgress, { text: (t: StudentTestState) => string; link?: string }> = {
  locked: { text: t => (t.units_left?.length === 1 ? `Locked. Finish “${t.units_left[0].title}” first.` : LOCKED) },
  making: { text: () => 'Not ready yet. It opens here once your faculty publishes it.' },
  open: { text: t => `${t.questions} questions, ${t.marks} marks. You take it once.`, link: 'Take the module test' },
  in_progress: { text: () => 'You’ve started. Your answers are saved.', link: 'Go on with the test' },
  marking: { text: () => 'Handed in. It’s being marked.', link: 'See how far it is' },
  ready: { text: t => (t.score === null ? 'Marked.' : `${t.score} out of ${t.marks}${t.unmarked ? ' so far' : ''}.`), link: 'Open your report card' },
};
export const testText = (test?: StudentTestState | null) => (test ? TEST[test.state].text(test) : LOCKED);

/** The goal at the end of a module's path: its test, as a scholar's cap. */
export function TestStop({ module: { module_no, test }, here, moment, onOpen }: { module: RoadmapModule; here: boolean; moment: Moment | null; onOpen: () => void }) {
  const state = test?.state ?? 'locked';
  const handedIn = !!test?.submitted_at || state === 'marking' || state === 'ready';
  const ready = !handedIn && (state === 'open' || state === 'in_progress');
  const opens = moment?.unit?.opened === 'test' && moment.unit.module === module_no;
  return (
    <li className={cx(styles.stop, styles.goal, handedIn ? styles.done : ready ? styles.ready : state === 'making' ? styles.waiting : styles.locked, here && styles.here)} data-state={state}>
      <h3 className={cx(opens && styles.opens)} style={opens ? at(timing(moment!.unit).arrive) : undefined}>
        <button type="button" aria-label={`Module test${module_no ? ` of module ${module_no}` : ''}. ${here ? 'You are here. ' : ''}${testText(test)}`} id={stopId(testKey(module_no))} data-stop={testKey(module_no)} className={styles.hit} aria-haspopup="dialog" aria-current={here ? 'step' : undefined} onClick={onOpen}>
          <span className={styles.face} data-spot>
            {here && ready && <span className={styles.pulse} />}
            <svg viewBox="0 0 150 112" aria-hidden="true">
              <path className={styles.cap} d="M36 52C36.500 62 35.500 71 36 80C50 94 100 95 114 80C114.500 71 113.500 62 114 52" />
              <path className={styles.cap} d="M75 9C96 18 119 28 142 39C120 50 98 60 75 70C52 60 30 50 8 39C30 28 53 18 75 9Z" data-top />
              {state !== 'locked' && <path className={styles.tassel} d="M75 39C93 41 112 45 128 49C129 58 128 68 128 77M128 77C124 84 123 91 122 98M128 77C128 85 128 92 129 99M128 77C132 84 134 90 136 97" />}
              {handedIn ? <path className={styles.tick} d="M58 40C64 43 69 47 73 53C78 43 86 33 95 26" />
                : !ready && state !== 'making' && <path className={styles.lock} d={LOCK} transform="translate(25 -11)" />}
              {opens && ready && <g transform="translate(25 -11)"><path className={cx(styles.lock, styles.unlocks)} style={at(timing(moment!.unit).arrive)} d={LOCK} /></g>}
            </svg>
          </span>
          <span className={styles.label}>
            {here && <span className={styles.hereTag}>You are here</span>}
            <span className={styles.title}>Module test</span>
            <span className={styles.state}>{testText(test)}</span>
          </span>
        </button>
      </h3>
    </li>
  );
}
