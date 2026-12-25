import React, { useEffect, useId, useLayoutEffect, useRef } from 'react';
import Link from 'next/link';
import { ChevronsRight, CircleDashed, Lock, X } from 'lucide-react';
import { Pen } from '@/app/components/Pen';
import { Button, ButtonLink } from '@/app/components/ui';
import type { ExamName, RoadmapModule, RoadmapUnit, Step } from '@/lib/api/types';
import { doodleFor } from '@/lib/doodles';
import { moduleName, moduleTestHref, skipUnitHref, unitCardsHref, unitHref, unitQuizHref } from '@/lib/queries';
import { openStep, STEP_ORDER, unitsBefore, unitState } from '@/lib/roadmapNext';
import Doodle from './Doodle';
import { stopId, TEST, testText } from './Stop';
import styles from './StopCard.module.css';

const STEPS: Record<Step, { label: string; start: string; again: string; anyway: string; after: string }> = {
  read: { label: 'Read', start: 'Start reading', again: 'Read again', anyway: 'Read it anyway', after: '' },
  flashcards: { label: 'Flashcards', start: 'Go to flashcards', again: 'See your scoreboard', anyway: 'Do the flashcards', after: 'Opens after the reading' },
  quiz: { label: 'Quiz', start: 'Take the quiz', again: 'Take the quiz again', anyway: 'Take the quiz', after: 'Opens after the flashcards' },
};
export const stepHref = (code: string, unit: RoadmapUnit, step: Step, exam?: ExamName) =>
  ({ read: unitHref, flashcards: unitCardsHref, quiz: unitQuizHref })[step](code, unit.id, exam);

const WIDTH = 380;
const EDGE = 12;

/** A slip of paper next to its stop, or at the bottom of a phone. The browser keeps the focus in it and closes it with Escape. */
function Card({ of, title, sub, children, onClose }: { of: string; title: string; sub: string; children: React.ReactNode; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();

  useLayoutEffect(() => {
    const el = dialog.current!;
    if (!el.open) el.showModal();
    const place = () => {
      const stop = document.getElementById(stopId(of))?.querySelector('[data-spot]')?.getBoundingClientRect();
      if (!stop) return;
      const [vw, vh] = [document.documentElement.clientWidth, window.innerHeight];
      const right = stop.right + EDGE + WIDTH + EDGE <= vw;
      const x = Math.max(EDGE, right ? stop.right + EDGE : stop.left - EDGE - WIDTH);
      const y = Math.max(EDGE, Math.min(stop.top - 20, vh - el.offsetHeight - EDGE));
      el.style.setProperty('--x', `${x + window.scrollX}px`);
      el.style.setProperty('--y', `${y + window.scrollY}px`);
    };
    place();
    window.addEventListener('resize', place);
    return () => window.removeEventListener('resize', place);
  }, [of]);
  useEffect(() => {
    const first = dialog.current?.querySelector<HTMLElement>('[data-main]') ?? dialog.current?.querySelector<HTMLElement>('a[href]') ?? dialog.current?.querySelector<HTMLElement>('button');
    first?.focus({ preventScroll: true });
  }, []);

  /** Outside of the card. On a computer that may be another stop, which then opens with the same click. */
  const outside = (e: React.MouseEvent) => {
    if (e.target !== e.currentTarget) return;
    dialog.current?.close();
    if (window.matchMedia('(min-width: 641px)').matches) {
      document.elementFromPoint(e.clientX, e.clientY)?.closest<HTMLElement>('[data-stop]')?.click();
    }
  };

  return (
    <dialog ref={dialog} className={styles.card} aria-labelledby={titleId} onClose={onClose} onClick={outside}>
      <div className={styles.paper}>
        <header className={styles.head}>
          <div>
            <h2 id={titleId}>{title}</h2>
            <p>{sub}</p>
          </div>
          <button type="button" className={styles.close} aria-label="Close" onClick={() => dialog.current?.close()}><X size={20} aria-hidden="true" /></button>
        </header>
        {children}
      </div>
    </dialog>
  );
}

export function UnitCard({ code, module, unit, exam, onClose, onGo }: {
  code: string;
  module: RoadmapModule;
  unit: RoadmapUnit;
  exam?: ExamName;
  onClose: () => void;
  /** To the card of another stop. */
  onGo: (key: string) => void;
}) {
  const state = unitState(unit);
  const next = openStep(unit);
  const before = state === 'locked' ? unitsBefore(module, unit) : [];
  const doodle = doodleFor(unit.title, unit.topics);
  return (
    <Card of={unit.id} title={unit.title} sub={`Unit ${module.units.indexOf(unit) + 1} of ${module.units.length} in ${moduleName(module)}`} onClose={onClose}>
      {state === 'locked' && (
        <p className={styles.locked}>
          <Lock size={18} aria-hidden="true" />
          <span>
            {before.length === 0 ? 'This unit is still locked.'
              : before.length === 1 ? `Locked. Finish “${before[0].title}” first.`
              : before.length === 2 ? `Locked. Finish “${before[0].title}” and “${before[1].title}” first.`
              : `Locked. Finish the ${before.length} units before it first. “${before[0].title}” is next.`}
          </span>
        </p>
      )}
      {state === 'skipped' && <p className={styles.note}>Skipped: you already knew this. You can still do its steps, and they earn XP.</p>}
      {unit.topics.length > 0 && (
        <div className={styles.topics}>
          <div>
            <h3>Topics</h3>
            <ul>{unit.topics.map(t => <li key={t}>{t}</li>)}</ul>
          </div>
          {doodle && <Doodle name={doodle} className={styles.doodle} />}
        </div>
      )}
      <ol className={styles.steps} aria-label="Steps">
        {STEP_ORDER.map(step => {
          const now = unit.steps[step];
          const { label, again, anyway, after } = STEPS[step];
          return (
            <li key={step} data-state={now}>
              <span className={styles.mark}>
                {now === 'done' ? <Pen mark="tick" /> : now === 'skipped' ? <ChevronsRight size={20} aria-hidden="true" />
                  : now === 'locked' ? <Lock size={16} aria-hidden="true" /> : <CircleDashed size={20} aria-hidden="true" />}
              </span>
              <span className={styles.step}>
                {label}
                <span className={styles.how}><span className="sr-only">: </span>{now === 'done' ? 'Done' : now === 'skipped' ? 'Skipped' : now === 'open' ? 'Next' : (state === 'open' && after) || 'Locked'}</span>
              </span>
              {(now === 'done' || now === 'skipped') && <Link href={stepHref(code, unit, step, exam)}>{now === 'done' ? again : anyway}</Link>}
            </li>
          );
        })}
      </ol>
      {next && <ButtonLink data-main variant="primary" wide href={stepHref(code, unit, next, exam)}>{STEPS[next].start}</ButtonLink>}
      {before.length > 0 && <Button data-main variant="primary" wide onClick={() => onGo(before[0].id)}>Go to {before[0].title}</Button>}
      {unit.skip && (
        <p className={styles.skip}>
          <Link href={skipUnitHref(code, unit.id, exam)} aria-label={`${unit.skip === 'started' ? 'Finish the quiz to skip' : 'I already know this'}: ${unit.title}`}>
            {unit.skip === 'started' ? 'Finish the quiz to skip this' : 'I already know this'}
          </Link>
        </p>
      )}
    </Card>
  );
}

export function TestCard({ code, module, of, onClose, onGo }: { code: string; module: RoadmapModule; of: string; onClose: () => void; onGo: (key: string) => void }) {
  const { test } = module;
  const state = test?.state ?? 'locked';
  const link = TEST[state].link;
  const left = state === 'locked' ? module.units.filter(u => test?.units_left?.some(l => l.id === u.id)) : [];
  return (
    <Card of={of} title="Module test" sub={moduleName(module)} onClose={onClose}>
      <p className={state === 'locked' ? styles.locked : styles.note}>
        {state === 'locked' && <Lock size={18} aria-hidden="true" />}
        <span>
          {testText(test)}
          {left.length > 1 && ` ${left.length} of ${module.units.length} are left.`}
          {state === 'ready' && !!test?.unmarked && ` ${test.unmarked === 1 ? 'One answer isn’t' : `${test.unmarked} answers aren’t`} marked yet.`}
        </span>
      </p>
      {link && <ButtonLink data-main wide variant={state === 'open' || state === 'in_progress' ? 'primary' : 'secondary'} href={moduleTestHref(code, module.module_no)}>{link}</ButtonLink>}
      {left.length > 0 && <Button data-main variant="primary" wide onClick={() => onGo(left[0].id)}>Go to {left[0].title}</Button>}
    </Card>
  );
}
