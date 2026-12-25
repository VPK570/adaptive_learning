import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { ArrowDown, ArrowUp, ChevronDown } from 'lucide-react';
import StepReward from '@/app/components/StepReward';
import Tally from '@/app/components/Tally';
import type { ExamName, Roadmap, RoadmapModule, RoadmapUnit, StepReward as Reward } from '@/lib/api/types';
import { moduleName, moduleTestHref } from '@/lib/queries';
import { isFinished, moduleState, nextUp, percentDone, type Next } from '@/lib/roadmapNext';
import { RING, road, roads, type Spot } from '@/lib/roadmapPath';
import { keep, load, type Moment } from '@/lib/roadmapSeen';
import { stepHref, TestCard, UnitCard } from './StopCard';
import { stopId, testKey, TestStop, timing, UnitStop } from './Stop';
import styles from './Roadmap.module.css';

const at = (ms: number) => ({ '--at': `${ms}ms` }) as React.CSSProperties;
const unitsDone = (units: RoadmapUnit[]) => `${units.filter(isFinished).length} of ${units.length} ${units.length === 1 ? 'unit' : 'units'} done`;
const shortName = (m: RoadmapModule) => (m.module_no ? `Module ${m.module_no}` : m.title);

/** XP and streak in this course (#210). */
export function Earned({ rewards }: { rewards: Roadmap['rewards'] }) {
  if (!rewards) return null;
  const { xp_total, streak_days: days, active_today } = rewards;
  return (
    <p className={styles.earned}>
      <strong>{xp_total.toLocaleString()} XP earned</strong>
      <span>
        {days > 0 && <Tally count={days} />}
        {days > 0 ? `${days}-day streak` : 'No streak yet'}
        {!active_today && (days > 0 ? '. Study today to keep it.' : '. Study today to start one.')}
      </span>
    </p>
  );
}

const DOING = { read: 'Read', flashcards: 'Flashcards for', quiz: 'Quiz on' };

/** The one thing to do now, by its name. */
function GoOn({ code, next, exam }: { code: string; next: Next; exam?: ExamName }) {
  if (next.kind === 'done') {
    return (
      <div className={styles.over}>
        <p>You’ve finished everything {exam ? `for ${exam}` : 'on this roadmap'}.</p>
        <Link href="/student/revision" className={styles.go}><strong>Go to revision</strong></Link>
      </div>
    );
  }
  if (next.kind === 'waiting') {
    return <div className={styles.over}><p>All units are done. The test of {shortName(next.module)} opens here once your faculty publishes it.</p></div>;
  }
  const [href, what] = next.kind === 'step'
    ? [stepHref(code, next.unit, next.step, exam), `${DOING[next.step]} “${next.unit.title}”`]
    : [moduleTestHref(code, next.module.module_no), `${next.module.test?.state === 'in_progress' ? 'Go on with the test' : 'Take the test'} of ${shortName(next.module)}`];
  return <Link href={href} className={styles.go} aria-label={`Continue: ${what}`}><strong>Continue</strong><span>{what}</span></Link>;
}

/** Chalk that breaks off as the stamp comes down. Where each bit goes is fixed, so a second render doesn't move it. */
const BITS = Array.from({ length: 36 }, (_, i) => {
  const turn = (i * 137.5 * Math.PI) / 180;
  const far = 80 + ((i * 53) % 130);
  return {
    '--dx': `${Math.round(Math.cos(turn) * far * 1.25)}px`, '--dy': `${Math.round(Math.sin(turn) * far * 0.7 - 34)}px`,
    '--turn': `${(i * 97) % 360}deg`, '--late': `${(i * 29) % 160}ms`, '--size': `${12 + (i * 7) % 11}px`,
  } as React.CSSProperties;
});
const BIT = ['M2 8L14 5', 'M3 12C5 3 12 3 13 11', 'M8 3V13M3 8H13', 'M6 7A2.500 2.500 0 1 0 6.200 7'];
const Confetti = () => (
  <span className={styles.confetti} aria-hidden="true">
    {BITS.map((style, i) => <svg key={i} viewBox="0 0 16 16" style={style}><path d={BIT[i % 4]} /></svg>)}
  </span>
);

/** The winding line and the stops on it. The line is measured from where the stops are, so any text size fits. */
function ModulePath({ module, moment, here, paid, onOpen }: {
  module: RoadmapModule; moment: Moment | null; here: string | null; paid: { unit: string; reward: Reward } | null; onOpen: (key: string) => void;
}) {
  const list = useRef<HTMLOListElement>(null);
  const [spots, setSpots] = useState<Spot[]>([]);
  // An observer reports before the browser paints, so the line is there in the first picture.
  useLayoutEffect(() => {
    const el = list.current!;
    const observer = new ResizeObserver(() => {
      const box = el.getBoundingClientRect();
      const now = [...el.querySelectorAll('[data-spot]')].map(s => {
        const r = s.getBoundingClientRect();
        return { x: Math.round(r.left - box.left + r.width / 2), y: Math.round(r.top - box.top + r.height / 2), r: Math.round(r.height / 2) };
      });
      setSpots(old => (JSON.stringify(old) === JSON.stringify(now) ? old : now));
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [here, module.units.length]);

  const drawn = moment?.unit?.finished ? module.units.findIndex(u => u.id === moment.unit!.id) : -1;
  const lines = roads(spots);
  const second = roads(spots, 1);
  const third = roads(spots, 2);
  return (
    <div className={styles.way}>
      <svg className={styles.road} aria-hidden="true">
        {spots.length > 0 && <path className={styles.walked} d={road({ x: spots[0].x + (spots[0].x < 200 ? 46 : -46), y: -30, r: 0 }, spots[0], 5)} />}
        {lines.map((d, i) => {
          const walked = !!module.units[i] && isFinished(module.units[i]);
          const now = i === drawn;
          const style = now ? at(timing(moment!.unit).line) : undefined;
          return (
            <g key={i} data-road={walked ? 'walked' : 'ahead'}>
              {(!walked || now) && <path className={styles.ahead} d={d} />}
              {walked && <path className={`${styles.edge} ${now ? styles.draw : ''}`} style={style} pathLength={1} d={second[i]} />}
              {walked && <path className={`${styles.walked} ${now ? styles.draw : ''}`} style={style} pathLength={1} d={d} />}
              {walked && !now && <path className={styles.speck} d={third[i]} />}
            </g>
          );
        })}
      </svg>
      <ol ref={list} className={styles.stops}>
        {module.units.map((unit, i) => (
          <UnitStop key={unit.id} unit={unit} number={i + 1} here={here === unit.id} moment={moment} onOpen={() => onOpen(unit.id)}>
            {paid?.unit === unit.id && (
              <div className={styles.paid} style={{ '--after': `${timing(moment?.unit).full - 250}ms` } as React.CSSProperties}><StepReward reward={paid.reward} /></div>
            )}
          </UnitStop>
        ))}
        <TestStop module={module} here={here === testKey(module.module_no)} moment={moment} onOpen={() => onOpen(testKey(module.module_no))} />
      </ol>
    </div>
  );
}

/** Which modules are folded up. One that got another unit since is shown again. */
function useFolded(key: string | null) {
  const [folded, setFolded] = useState<string[]>(() => (key && load<string[]>(key, Array.isArray)) || []);
  const name = (m: RoadmapModule) => `${m.module_no}:${m.units.length}`;
  const toggle = (m: RoadmapModule) => {
    const next = folded.includes(name(m)) ? folded.filter(f => f !== name(m)) : [...folded, name(m)];
    setFolded(next);
    if (key) keep(key, next);
  };
  return [(m: RoadmapModule) => moduleState(m) === 'done' && folded.includes(name(m)), toggle] as const;
}

/** The way back when the student has scrolled away from where they are. */
function BackToPlace({ of }: { of: string }) {
  const [away, setAway] = useState<'up' | 'down' | null>(null);
  useEffect(() => {
    const stop = document.getElementById(stopId(of));
    if (!stop) return;
    // Less the bars of the app at the top and bottom of a phone.
    const observer = new IntersectionObserver(([e]) => setAway(e.isIntersecting ? null : e.boundingClientRect.top < 200 ? 'up' : 'down'), { rootMargin: '-56px 0px -72px' });
    observer.observe(stop);
    return () => observer.disconnect();
  }, [of]);
  if (!away) return null;
  const Arrow = away === 'up' ? ArrowUp : ArrowDown;
  return (
    <button type="button" className={styles.toPlace} onClick={() => {
      const stop = document.getElementById(stopId(of));
      const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      stop?.focus({ preventScroll: true });
      stop?.scrollIntoView({ block: 'center', behavior: still ? 'auto' : 'smooth' });
    }}>
      <Arrow size={18} aria-hidden="true" />Back to my place
    </button>
  );
}

/** The roadmap as one school board: how far the student is, and the way there in chalk (#226). */
export default function Board({ code, modules, exam, rewards, target, paid, moment, foldKey }: {
  code: string;
  modules: RoadmapModule[];
  exam?: ExamName;
  rewards: Roadmap['rewards'];
  /** The unit in the URL: the one just worked on, or linked to. */
  target: string | null;
  paid: Reward | null;
  moment: Moment | null;
  foldKey: string | null;
}) {
  const units = modules.flatMap(m => m.units);
  const next = nextUp(modules, target)!;
  const here = next.kind === 'step' ? next.unit.id : next.kind === 'done' ? null : testKey(next.module.module_no);
  const [isFolded, toggle] = useFolded(foldKey);

  // Coming back from a unit puts the student at what it opened, and again if that is only known a moment later. Not
  // once they have gone on by themselves.
  const targetModule = modules.find(m => m.units.some(u => u.id === target));
  const shown = targetModule && isFolded(targetModule) ? null : targetModule;
  const goal = !shown ? null : next.kind !== 'done' && next.module === shown ? here : target;
  const placed = useRef<HTMLElement | null>(null);
  useEffect(() => {
    const stop = goal && document.getElementById(stopId(goal));
    if (!stop || stop === placed.current || (placed.current && document.activeElement !== placed.current)) return;
    placed.current = stop;
    stop.scrollIntoView({ block: 'center' });
    stop.focus({ preventScroll: true });
  }, [goal]);
  // Without a unit in the URL, as after a module test, what has changed is brought into view.
  useEffect(() => {
    if (!moment || target || window.scrollY > 10) return;
    const place = moment.module !== undefined ? `module-${moment.module}` : stopId(moment.unit!.id);
    document.getElementById(place)?.scrollIntoView({ block: moment.module !== undefined ? 'start' : 'center' });
  }, [moment, target]);

  const [card, setCard] = useState<string | null>(null);
  const cardModule = modules.find(m => testKey(m.module_no) === card || m.units.some(u => u.id === card));
  const cardUnit = cardModule?.units.find(u => u.id === card);
  const close = (key: string) => {
    setCard(now => (now === key ? null : now)); // another one may be open already
    document.getElementById(stopId(key))?.focus();
  };
  const go = (key: string) => {
    document.getElementById(stopId(key))?.scrollIntoView({ block: 'center' });
    setCard(key);
  };

  return (
    <div className={styles.board}>
      <div className={styles.summary}>
        <div className={styles.far}>
          <p className={styles.percent}><strong>{percentDone(modules)}%</strong> <span>of {exam ?? 'the course'}</span></p>
          <p className={styles.dim}>{unitsDone(units)}</p>
        </div>
        <Earned rewards={rewards} />
        <GoOn code={code} next={next} exam={exam} />
        <p className={styles.key} aria-hidden="true">
          <span>Quiz</span>
          <svg viewBox="0 0 100 100">{RING.map(d => <path key={d} d={d} />)}</svg>
          <span>Read</span>
          <span>Flashcards</span>
        </p>
      </div>

      {modules.map(m => {
        const folded = isFolded(m);
        const finished = moduleState(m) === 'done';
        const now = moment?.module === m.module_no;
        const id = `module-${m.module_no}`;
        return (
          <section key={m.module_no} className={styles.module} aria-labelledby={id}>
            <header className={styles.banner}>
              <div className={styles.bannerText}>
                <h2 id={id}>{moduleName(m)}</h2>
                <p>{m.units.length ? `${unitsDone(m.units)}, ${m.percent}%` : 'No units yet.'}</p>
              </div>
              {finished && (
                <div className={styles.end}>
                  <span className={`${styles.stamp} ${now ? styles.stamped : ''}`} style={now ? at(timing(moment!.unit).stamp) : undefined}>
                    Finished
                    {now && <Confetti />}
                  </span>
                  <button type="button" className={styles.fold} aria-expanded={!folded} aria-controls={`${id}-units`} onClick={() => toggle(m)}>
                    {folded ? 'Show units' : 'Hide units'}<span className="sr-only"> of {moduleName(m)}</span><ChevronDown size={18} aria-hidden="true" />
                  </button>
                </div>
              )}
            </header>
            {m.units.length > 0 && (
              <div id={`${id}-units`} hidden={folded}>
                {!folded && <ModulePath module={m} here={here} moment={moment} paid={paid && target ? { unit: target, reward: paid } : null} onOpen={setCard} />}
              </div>
            )}
          </section>
        );
      })}

      <div className={styles.toPlaceBox}>{here && <BackToPlace key={here} of={here} />}</div>
      <div className={styles.tray} aria-hidden="true">
        <svg viewBox="0 0 220 34">
          <path className={styles.stick} d="M8 25L46 23.500M58 25.500L82 25" />
          <path className={styles.felt} d="M118 20H206V31H118Z" />
          <path className={styles.wood} d="M114 10C114 7 116 6 119 6H205C208 6 210 7 210 10V20H114Z" />
        </svg>
      </div>

      {cardUnit && <UnitCard key={card} code={code} module={cardModule!} unit={cardUnit} exam={exam} onClose={() => close(card!)} onGo={go} />}
      {cardModule && !cardUnit && <TestCard key={card} code={code} module={cardModule} of={card!} onClose={() => close(card!)} onGo={go} />}
    </div>
  );
}
