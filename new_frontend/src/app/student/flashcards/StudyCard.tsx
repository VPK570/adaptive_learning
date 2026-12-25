import React, { useEffect, useRef } from 'react';
import { History } from 'lucide-react';
import { StudyText } from '@/app/components/Markdown';
import { Button } from '@/app/components/ui';
import styles from './Flashcards.module.css';

/**
 * One flashcard to turn and rate, with the mouse or the keyboard. `index` tells the cards of a round apart:
 * a new one mounts face-up without animating back, which would show its answer mid-flip.
 */
export default function StudyCard({ card, index, flipped, onFlip, onRate, busy = false }: {
  /** `from_unit`: an old mistake from this earlier unit (#208). */
  card: { question: string; answer: string; from_unit?: string | null };
  index: number;
  flipped: boolean;
  onFlip: (flipped: boolean) => void;
  /** `latencyMs`: how long the card was on screen. */
  onRate: (known: boolean, latencyMs: number) => void;
  /** The last rating is still being saved. */
  busy?: boolean;
}) {
  const cardRef = useRef<HTMLDivElement>(null);
  const shownAt = useRef(0);
  useEffect(() => {
    shownAt.current = Date.now();
    // Rating a card hides the rating buttons; keep focus on the card.
    cardRef.current?.focus({ preventScroll: true });
  }, [index]);
  const rate = (known: boolean) => onRate(known, Math.max(0, Date.now() - shownAt.current));

  const onKeyRef = useRef<(e: KeyboardEvent) => void>(() => {});
  useEffect(() => {
    onKeyRef.current = e => {
      if (e.altKey || e.ctrlKey || e.metaKey) return;
      const target = e.target as HTMLElement | null;
      // Leave typing and other buttons alone; the card itself handles its own keys.
      if (target?.closest('input, textarea, select, [contenteditable="true"], [role="dialog"]')) return;
      if (target && target.tagName === 'BUTTON') return;
      if (e.code === 'Space') {
        if (target?.closest('[data-flashcard]')) return;
        e.preventDefault();
        onFlip(!flipped);
        return;
      }
      if (flipped && !busy && !e.repeat) {
        if (e.code === 'ArrowRight' || e.code === 'KeyD') rate(true);
        if (e.code === 'ArrowLeft' || e.code === 'KeyA') rate(false);
      }
    };
  });
  useEffect(() => {
    const handler = (e: KeyboardEvent) => onKeyRef.current(e);
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, []);

  const origin = card.from_unit && (
    <p className={styles.origin}><History size={15} aria-hidden="true" />An old mistake, from “{card.from_unit}”</p>
  );

  return (
    <>
      <div
        ref={cardRef}
        className={styles.card}
        data-flashcard
        role="button"
        tabIndex={0}
        aria-pressed={flipped}
        onClick={() => onFlip(!flipped)}
        onKeyDown={e => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            if (!e.repeat) onFlip(!flipped);
          }
        }}
      >
        <div key={index} className={`${styles.inner} ${flipped ? styles.flipped : ''}`}>
          <div className={styles.front} aria-hidden={flipped}>
            {origin}
            <div className={styles.face}><StudyText text={card.question} /></div>
            <p className={styles.turn}>Turn the card to check</p>
          </div>
          <div className={styles.back} aria-hidden={!flipped}>
            {origin}
            <p className={styles.asked}><StudyText text={card.question} /></p>
            <div className={styles.face}><StudyText text={card.answer} /></div>
          </div>
        </div>
      </div>

      {/* The visible card is the button's name, so its text is read; the answer is announced on turning. */}
      <p className="sr-only" role="status">{flipped ? `Answer: ${card.answer}` : ''}</p>

      <div className={styles.rate}>
        {flipped ? (
          <>
            <Button size="lg" disabled={busy} onClick={() => rate(false)}>Still learning</Button>
            <Button size="lg" variant="primary" disabled={busy} onClick={() => rate(true)}>Got it</Button>
          </>
        ) : (
          <Button size="lg" wide onClick={() => { onFlip(true); cardRef.current?.focus({ preventScroll: true }); }}>Show answer</Button>
        )}
      </div>
      <p className={styles.keys}>Space turns the card. Left arrow for still learning, right arrow for got it.</p>
    </>
  );
}
