import React from 'react';
import { StudyText } from './Markdown';
import { Pen } from './Pen';
import type { ScriptItem } from '@/lib/api/types';
import { duration, friendlyDate } from '@/lib/study';
import styles from './MarkedAnswer.module.css';

export const RESULT: Record<ScriptItem['result'], string> = {
  right: 'Right', partly: 'Partly right', wrong: 'Wrong', unmarked: 'Not marked yet', cancelled: 'Cancelled',
};

type Piece = { text: string; points: number[] };

/** The answer cut up at the words that earned marks, with the numbers of the points they are for. */
function pieces(text: string, points: NonNullable<ScriptItem['points']>): Piece[] {
  const found: { from: number; to: number; point: number }[] = [];
  points.forEach((p, i) => p.evidence?.split(' … ').forEach(part => {
    const words = part.trim().split(/\s+/).map(w => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
    const hit = new RegExp(words.join('\\s+'), 'i').exec(text);
    if (hit) found.push({ from: hit.index, to: hit.index + hit[0].length, point: i + 1 });
  }));
  // Points can share words, so cut at every start and end.
  const cuts = [...new Set([0, text.length, ...found.flatMap(f => [f.from, f.to])])].sort((a, b) => a - b);
  return cuts.slice(0, -1).map((from, i) => ({
    text: text.slice(from, cuts[i + 1]),
    points: found.filter(f => f.from <= from && f.to >= cuts[i + 1]).map(f => f.point),
  }));
}

/**
 * One question of a marked test, like a page that comes back from the teacher: the answer on the left with
 * the words underlined that earned marks, and the marks per point in the margin. For the report card (#216)
 * and for faculty (#217).
 */
export default function MarkedAnswer({ item, own, link, children }: {
  item: ScriptItem;
  /** The reader is the student whose answer it is. */
  own: boolean;
  /** Where the answer is in the notes. */
  link?: React.ReactNode;
  /** More for the margin. */
  children?: React.ReactNode;
}) {
  const { result, points } = item;
  const last = item.changes.at(-1);
  const old = last && last.before !== null && last.before !== last.after ? last.before : null;
  const cut = points ? pieces(item.text, points) : [];
  return (
    <article className={styles.page} id={`question-${item.number}`} aria-label={`Question ${item.number}, ${RESULT[result].toLowerCase()}`} tabIndex={-1}>
      <div className={styles.work}>
        <h3><span className={styles.number}>{item.number}.</span> <span><StudyText text={item.question} /></span></h3>
        {item.options ? (
          <ol className={styles.options}>
            {item.options.map((o, i) => {
              const chosen = i === item.choice;
              const correct = i === item.correct_index;
              return (
                <li key={i} className={correct ? styles.correct : undefined}>
                  <span className={styles.letter}>{'ABCD'[i]}{chosen && <Pen mark="ring" className={styles.ring} />}</span>
                  <span><StudyText text={o} /></span>
                  {correct ? <span className={styles.sign}><Pen mark="tick" /></span> : chosen ? <span className={styles.sign}><Pen mark="cross" /></span> : null}
                  <span className="sr-only">{[chosen && (own ? 'your answer' : 'chosen'), correct && 'correct'].filter(Boolean).join(', ')}</span>
                </li>
              );
            })}
            {item.blank && <li className={styles.blank}>No answer</li>}
          </ol>
        ) : (
          <div className={styles.written}>
            <p className="sr-only">{own ? 'Your answer' : 'Answer'}</p>
            {item.blank ? <p className={styles.blank}>Left blank</p> : (
              <p className={styles.lines}>
                {cut.map((c, i) => (c.points.length ? (
                  <span key={i} className={styles.earned}>{c.text}
                    {/* The number stands after the last piece of its words. */}
                    {c.points.filter(p => !cut[i + 1]?.points.includes(p)).map(p => <sup key={p}><span className="sr-only">for point </span>{p}</sup>)}
                  </span>
                ) : <React.Fragment key={i}>{c.text}</React.Fragment>))}
              </p>
            )}
          </div>
        )}
        {item.answer && (
          <div className={styles.model}>
            <p className={styles.label}>{item.options ? 'Why' : 'Model answer'}</p>
            <StudyText text={item.answer} />
          </div>
        )}
        {link}
      </div>

      <div className={styles.margin}>
        <p className={styles.marks}>
          {result === 'cancelled' ? <span className={styles.none}>Cancelled</span>
            : result === 'unmarked' ? <><span className={styles.open}>?</span> <span className={styles.of}>out of {item.of}</span></>
            : <>{old !== null && <del><span className="sr-only">Before: </span>{old}</del>} <strong>{item.marks}</strong> <span className={styles.of}>out of {item.of}</span></>}
        </p>
        {result !== 'cancelled' && item.changes.map((c, i) => (
          <div key={i} className={styles.change}>
            {c.note && <p className={styles.note}>“{c.note}”</p>}
            <p>{c.before === null ? 'Marked' : c.before === c.after ? `Looked at again, still ${c.after}` : `Changed from ${c.before} to ${c.after}`} by {c.by ?? 'your faculty'}, {friendlyDate(c.at).replace(/^(Today|Yesterday)$/, d => d.toLowerCase())}</p>
          </div>
        ))}
        {result === 'cancelled' && <p>This question doesn’t count, for anyone.</p>}
        {result === 'unmarked' && <p>{own ? 'This one couldn’t be marked yet. It’s tried again by itself, and it isn’t a zero.' : 'Marking failed. It’s tried again by itself.'}</p>}
        {points && result !== 'cancelled' && (
          <ol className={styles.points}>
            {points.map((p, i) => (
              <li key={i}>
                <span className={styles.sign}>{p.given ? <Pen mark="tick" /> : p.given === 0 ? <Pen mark="cross" /> : <span className={styles.dot} />}</span>
                <span>
                  <span className={styles.point}>{i + 1}.</span> <StudyText text={p.text} />{' '}
                  <span className={styles.worth}>{p.given === null ? `(${p.marks})` : `${p.given} of ${p.marks}`}</span>
                </span>
              </li>
            ))}
          </ol>
        )}
        {item.pace && !item.blank && (
          <p className={styles.note}>{duration(Math.round(item.ms / 1000))}: {item.pace === 'slow' ? `slower than usual for ${own ? 'you' : 'this student'}` : `quicker than usual for ${own ? 'you' : 'this student'}`}</p>
        )}
        {children}
      </div>
    </article>
  );
}
