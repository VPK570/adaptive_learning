import React from 'react';
import { StudyText } from '@/app/components/Markdown';
import SourceLink from '@/app/components/SourceLink';
import { Mark } from '@/app/components/ui';
import type { Scoreboard as Board, ScoredCard } from '@/lib/api/types';
import type { MarkerColour } from '@/lib/markers';
import { Pen, type PenMark } from '@/app/components/Pen';
import styles from './Scoreboard.module.css';

/** How long the pen takes from one card to the next. */
const PACE_MS = 70;

const count = (cards: ScoredCard[], result: ScoredCard['result']) => cards.filter(c => c.result === result).length;

/**
 * How both rounds went, as a teacher's mark register (#204): a column per card and a line per round, with a
 * green loop around what was wrong first and right the second time.
 */
export default function Scoreboard({ board, course, colour, fresh }: {
  board: Board;
  course: string;
  colour: MarkerColour;
  /** The rounds have just ended: the marks are written in front of the student. Otherwise they are there. */
  fresh: boolean;
}) {
  const own = board.cards.filter(c => !c.from_unit);
  const old = board.cards.filter(c => c.from_unit);
  const missed = (cards: ScoredCard[]) => cards.filter(c => c.result === 'wrong');
  const topics = [...new Set(own.map(c => c.topic))]
    .map(topic => {
      const cards = own.filter(c => c.topic === topic);
      return { topic, total: cards.length, wrong: count(cards, 'wrong') };
    })
    .filter(t => t.wrong > 0)
    .sort((a, b) => b.wrong / b.total - a.wrong / a.total);
  const list = (cards: ScoredCard[]) => (
    <ul className={styles.cards}>
      {cards.map(card => (
        <li key={board.cards.indexOf(card)}>
          <p className={styles.question}><StudyText text={card.question} /></p>
          <div className={styles.answer}><StudyText text={card.answer} /></div>
          {card.gone && <p className={styles.note}>Your faculty has taken this card out since. You won’t be asked it again.</p>}
          {card.redone && <p className={styles.note}>You got it when you went over it again.</p>}
          <SourceLink course={course} source={card.source} id={`board-${board.cards.indexOf(card)}`} about={card.question} />
        </li>
      ))}
    </ul>
  );

  return (
    <div className={styles.board}>
      <section aria-label="This unit’s cards">
        <Register cards={own} fresh={fresh} />
      </section>
      {old.length > 0 && (
        <section aria-labelledby="old-title">
          <h2 id="old-title" className={styles.title}>Old mistakes, asked again</h2>
          <p className={styles.small}>From {[...new Set(old.map(c => c.from_unit))].join(', ')}. They aren’t part of the score above.</p>
          <Register cards={old} fresh={fresh} after={own.length} />
          {missed(old).length > 0 && list(missed(old))}
        </section>
      )}
      {topics.length > 0 && (
        <section aria-labelledby="topics-title">
          <h2 id="topics-title" className={styles.title}>Topics that need work</h2>
          <ul className={styles.topics}>
            {topics.map(t => (
              <li key={t.topic}>
                <span><Mark value={1 - t.wrong / t.total} colour={colour}>{t.topic}</Mark></span>
                <span className={styles.small}>{t.wrong} of {t.total} still wrong</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {missed(own).length > 0 && (
        <section aria-labelledby="missed-title">
          <h2 id="missed-title" className={styles.title}>Still learning</h2>
          {list(missed(own))}
        </section>
      )}
    </div>
  );
}

/** `after`: cards that are marked before these. */
function Register({ cards, fresh, after = 0 }: { cards: ScoredCard[]; fresh: boolean; after?: number }) {
  const rounds = Math.max(...cards.map(c => c.rounds.length));
  // One pen: it goes through round 1, then round 2.
  const delay = (round: number, i: number) => (fresh ? `${(after + round * cards.length + i) * PACE_MS}ms` : undefined);
  const mark = (known: boolean): PenMark => (known ? 'tick' : 'cross');
  const key: [PenMark | 'corrected', number, string][] = [
    ['tick', count(cards, 'right'), 'right'],
    ['corrected', count(cards, 'corrected'), 'corrected in round 2'],
    ['cross', count(cards, 'wrong'), 'still wrong'],
  ];
  return (
    <>
      <div className={`${styles.register} ${fresh ? styles.fresh : ''}`} style={{ '--cards': cards.length } as React.CSSProperties}>
        {Array.from({ length: rounds }, (_, round) => {
          const asked = cards.filter(c => c.rounds[round] != null);
          return (
            <div key={round} className={styles.round}>
              <p>
                <span className={styles.roundName}>Round {round + 1}</span>
                <span className="sr-only">: </span>
                <span>{asked.length ? `${asked.filter(c => c.rounds[round]).length} of ${asked.length} known` : 'No cards'}</span>
              </p>
              <div className={styles.marks} aria-hidden="true">
                {cards.map((card, i) => {
                  const known = card.rounds[round];
                  return (
                    <span key={i} style={{ '--at': delay(round, i), '--tilt': `${((i * 7 + round * 5) % 11) - 5}deg` } as React.CSSProperties}>
                      {known != null && <Pen mark={mark(known)} />}
                      {round === 1 && card.result === 'corrected' && <Pen mark="loop" className={styles.loop} />}
                    </span>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>
      <ul className={styles.key}>
        {key.map(([what, n, label]) => (what === 'corrected' && rounds < 2 ? null : (
          <li key={label}>
            <span className={styles.keyMark}>{what === 'corrected' ? <><Pen mark="tick" /><Pen mark="ring" className={styles.keyRing} /></> : <Pen mark={what} />}</span>
            <span><strong>{n}</strong> {label}</span>
          </li>
        )))}
      </ul>
    </>
  );
}
