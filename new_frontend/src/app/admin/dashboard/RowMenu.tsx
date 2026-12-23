"use client";

import React, { useEffect, useId, useRef, useState } from 'react';
import { MoreHorizontal } from 'lucide-react';
import styles from './Admin.module.css';

export interface RowAction {
  label: string;
  onSelect: () => void;
  danger?: boolean;
}

/** One "more" button per row, opening its actions. Arrow keys move, Escape closes and returns focus. */
export default function RowMenu({ label, items, busy, note }: {
  label: string;
  items: RowAction[];
  busy?: boolean;
  /** Shown instead of actions when there are none. */
  note?: string;
}) {
  const id = useId();
  const [at, setAt] = useState<{ top?: number; bottom?: number; right: number } | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);

  // Fixed to the window, so the table's own scrolling can't clip it.
  const place = () => {
    const box = button.current!.getBoundingClientRect();
    if (box.bottom < 0 || box.top > window.innerHeight) return setAt(null);
    const right = document.documentElement.clientWidth - box.right;
    setAt(box.bottom + 270 > window.innerHeight
      ? { bottom: window.innerHeight - box.top + 4, right }
      : { top: box.bottom + 4, right });
  };

  const open = !!at;
  useEffect(() => {
    if (!open) return;
    menu.current?.querySelector<HTMLElement>('[role=menuitem]')?.focus({ preventScroll: true });
    const close = (e: Event) => {
      const target = e.target as Node;
      if (!menu.current?.contains(target) && !button.current?.contains(target)) setAt(null);
    };
    document.addEventListener('pointerdown', close);
    // Scrolling moves the menu with its row: a page still gliding to a stop must not close it.
    window.addEventListener('scroll', place, true);
    window.addEventListener('resize', place);
    return () => {
      document.removeEventListener('pointerdown', close);
      window.removeEventListener('scroll', place, true);
      window.removeEventListener('resize', place);
    };
  }, [open]);

  const toggle = () => (at ? setAt(null) : place());

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape' || e.key === 'Tab') {
      setAt(null);
      button.current?.focus();
      if (e.key === 'Escape') e.preventDefault();
      return;
    }
    const all = [...(menu.current?.querySelectorAll<HTMLElement>('[role=menuitem]') ?? [])];
    const i = all.indexOf(document.activeElement as HTMLElement);
    const next = { ArrowDown: (i + 1) % all.length, ArrowUp: (i - 1 + all.length) % all.length, Home: 0, End: all.length - 1 }[e.key];
    if (next === undefined || !all.length) return;
    e.preventDefault();
    all[next].focus();
  };

  if (items.length === 0) return <span className={styles.self} title={note}>You</span>;

  return (
    <>
      <button ref={button} type="button" className={styles.more} onClick={toggle} disabled={busy}
        aria-label={label} aria-haspopup="menu" aria-expanded={open} aria-controls={at ? id : undefined}>
        <MoreHorizontal size={20} aria-hidden="true" />
      </button>
      {at && (
        <div ref={menu} id={id} role="menu" aria-label={label} className={styles.menu} style={at} onKeyDown={onKeyDown}>
          {items.map(item => (
            <button key={item.label} type="button" role="menuitem" tabIndex={-1} className={item.danger ? styles.menuDanger : undefined}
              onClick={() => { setAt(null); button.current?.focus(); item.onSelect(); }}>
              {item.label}
            </button>
          ))}
        </div>
      )}
    </>
  );
}
