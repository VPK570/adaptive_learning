"use client";

import React, { useEffect, useId, useRef } from 'react';
import Link from 'next/link';
import { Loader2, Minus, Plus } from 'lucide-react';
import { markerFor, markerVar, type MarkerColour } from '@/lib/markers';
import styles from './ui.module.css';

const cx = (...parts: (string | false | null | undefined)[]) => parts.filter(Boolean).join(' ');

/* ── Buttons ─────────────────────────────────────────────── */

type Look = {
  /** primary: the one main action. secondary: outlined. quiet: text only. danger: destroys something. */
  variant?: 'primary' | 'secondary' | 'quiet' | 'danger';
  size?: 'md' | 'sm' | 'lg';
  /** Stretch to the container. */
  wide?: boolean;
};

const lookClass = ({ variant = 'secondary', size = 'md', wide }: Look, extra?: string) =>
  cx(styles.btn, styles[variant], styles[size], wide && styles.wide, extra);

export function Button({ variant, size, wide, busy = false, className, children, type = 'button', ...rest }:
  Look & { busy?: boolean } & React.ComponentProps<'button'>) {
  return (
    <button type={type} className={lookClass({ variant, size, wide }, className)} aria-busy={busy || undefined} {...rest}>
      {busy && <Loader2 size={16} className={styles.spinner} aria-hidden="true" />}
      {children}
    </button>
  );
}

export function ButtonLink({ variant, size, wide, className, ...rest }: Look & React.ComponentProps<typeof Link>) {
  return <Link className={lookClass({ variant, size, wide }, className as string)} {...rest} />;
}

/* ── Page furniture ──────────────────────────────────────── */

export function PageHead({ title, children, actions }: {
  title: React.ReactNode;
  /** One sentence under the title. */
  children?: React.ReactNode;
  actions?: React.ReactNode;
}) {
  return (
    <header className={styles.head}>
      <div className={styles.headText}>
        <h1 className={styles.headTitle}>{title}</h1>
        {children && <p className={styles.headLede}>{children}</p>}
      </div>
      {actions && <div className={styles.headActions}>{actions}</div>}
    </header>
  );
}

/** Something went wrong, or needs saying. Errors with a retry are announced. */
export function Notice({ tone = 'error', children, onRetry, retrying = false, retryLabel = 'Try again', className }: {
  tone?: 'error' | 'info' | 'warn';
  children: React.ReactNode;
  onRetry?: () => void;
  retrying?: boolean;
  retryLabel?: string;
  className?: string;
}) {
  return (
    <div className={cx(styles.notice, styles[`notice_${tone}`], className)} role={tone === 'error' ? 'alert' : 'status'}>
      <div className={styles.noticeText}>{children}</div>
      {onRetry && (
        <Button size="sm" onClick={onRetry} disabled={retrying}>{retrying ? 'Retrying…' : retryLabel}</Button>
      )}
    </div>
  );
}

/** An empty place that says what to do next. */
export function Empty({ title, children, action }: { title?: string; children?: React.ReactNode; action?: React.ReactNode }) {
  return (
    <div className={styles.empty}>
      {title && <p className={styles.emptyTitle}>{title}</p>}
      {children && <p className={styles.emptyText}>{children}</p>}
      {action && <div className={styles.emptyAction}>{action}</div>}
    </div>
  );
}

/** Ruled lines where content is about to appear. */
export function Loading({ label, lines = 4 }: { label: string; lines?: number }) {
  return (
    <div className={styles.loading} role="status" aria-label={label}>
      {Array.from({ length: lines }, (_, i) => <span key={i} style={{ width: `${92 - ((i * 23) % 47)}%` }} />)}
    </div>
  );
}

export function Tag({ tone = 'plain', children, title }: {
  tone?: 'plain' | 'good' | 'bad' | 'warn';
  children: React.ReactNode;
  title?: string;
}) {
  return <span className={cx(styles.tag, styles[`tag_${tone}`])} title={title}>{children}</span>;
}

/* ── The highlighter ─────────────────────────────────────── */

/**
 * Text with a highlighter stroke over the first `value` (0-1) of it: how much of the thing named is known.
 * The stroke follows the text over line breaks. Give the number in text next to it as well.
 */
export function Mark({ value, colour = 'yellow', children, delay = 0 }: {
  value: number;
  colour?: MarkerColour;
  children: React.ReactNode;
  /** Milliseconds, to let a list be marked line by line. */
  delay?: number;
}) {
  const pct = Math.round(Math.min(1, Math.max(0, value || 0)) * 100);
  return (
    <span
      className={styles.mark}
      style={{ '--fill': `${pct}%`, '--marker': markerVar(colour), animationDelay: `${delay}ms` } as React.CSSProperties}
    >
      {children}
    </span>
  );
}

/** A plain highlighter stroke as a progress bar, where there is no name to draw it over. */
export function Stroke({ percent, label, colour = 'yellow' }: { percent: number; label: string; colour?: MarkerColour }) {
  const pct = Math.round(Math.min(100, Math.max(0, percent || 0)));
  return (
    <div className={styles.stroke} role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}>
      <div style={{ width: `${pct}%`, background: markerVar(colour) }} />
    </div>
  );
}

/* ── Choosing ────────────────────────────────────────────── */

export function Segmented<T extends string>({ label, options, value, onChange }: {
  label: string;
  options: { value: NoInfer<T>; label: string }[];
  value: T;
  onChange: (v: T) => void;
}) {
  return (
    <div className={styles.segmented} role="group" aria-label={label}>
      {options.map(o => (
        <button key={o.value} type="button" aria-pressed={value === o.value} onClick={() => onChange(o.value)}>{o.label}</button>
      ))}
    </div>
  );
}

/** Section tabs. Arrow keys move between them; panels are `${idPrefix}-panel-${key}`. */
export function Tabs<K extends string>({ label, idPrefix, items, active, onChange }: {
  label: string;
  idPrefix: string;
  items: { key: K; label: React.ReactNode }[];
  active: K;
  onChange: (key: K) => void;
}) {
  const onKeyDown = (e: React.KeyboardEvent) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    const next = items[(items.findIndex(t => t.key === active) + step + items.length) % items.length];
    onChange(next.key);
    document.getElementById(`${idPrefix}-tab-${next.key}`)?.focus();
  };
  return (
    <div className={styles.tabs} role="tablist" aria-label={label} onKeyDown={onKeyDown}>
      {items.map(t => (
        <button
          key={t.key}
          id={`${idPrefix}-tab-${t.key}`}
          type="button"
          role="tab"
          aria-selected={active === t.key}
          aria-controls={`${idPrefix}-panel-${t.key}`}
          tabIndex={active === t.key ? 0 : -1}
          onClick={() => onChange(t.key)}
        >
          {t.label}
        </button>
      ))}
    </div>
  );
}

/** The course you are working in. The same control on every page that needs one. */
export function CoursePicker({ courses, value, onChange, label = 'Course' }: {
  courses: { course_code: string; course_name: string }[];
  value: string;
  onChange: (code: string) => void;
  label?: string;
}) {
  const name = useId();
  const codes = courses.map(c => c.course_code);
  const row = useRef<HTMLDivElement>(null);
  // On a phone the row scrolls sideways: bring the chosen course into view, without moving the page.
  useEffect(() => {
    const chosen = row.current?.querySelector<HTMLElement>('label:has(:checked)');
    if (row.current && chosen) row.current.scrollLeft = chosen.offsetLeft - row.current.offsetLeft - 24;
  }, [value, courses.length]);
  return (
    <div ref={row} className={styles.courses} role="radiogroup" aria-label={label}>
      {courses.map(c => (
        <label key={c.course_code} className={styles.course} title={c.course_code}>
          <input
            type="radio"
            name={name}
            value={c.course_code}
            checked={value === c.course_code}
            onChange={() => onChange(c.course_code)}
          />
          <span style={{ '--marker': markerVar(markerFor(c.course_code, codes)) } as React.CSSProperties}>{c.course_name}</span>
        </label>
      ))}
    </div>
  );
}

/** A small whole number with minus and plus. */
export function Stepper({ label, value, min, max, onChange, fewer, more }: {
  label: string;
  value: number;
  min: number;
  max: number;
  onChange: (n: number) => void;
  /** Accessible names of the two buttons, e.g. "Fewer cards". */
  fewer: string;
  more: string;
}) {
  const id = useId();
  return (
    <div>
      <span id={id} className={styles.fieldLabel}>{label}</span>
      <div className={styles.stepper} role="group" aria-labelledby={id}>
        <button type="button" aria-label={fewer} disabled={value <= min} onClick={() => onChange(Math.max(min, value - 1))}>
          <Minus size={18} aria-hidden="true" />
        </button>
        <output aria-live="polite">{value}</output>
        <button type="button" aria-label={more} disabled={value >= max} onClick={() => onChange(Math.min(max, value + 1))}>
          <Plus size={18} aria-hidden="true" />
        </button>
      </div>
    </div>
  );
}

/** On/off chips, any number of them on. */
export function ToggleChips<T extends string | number>({ label, options, selected, onToggle, hint }: {
  label: string;
  options: { value: T; label: string }[];
  selected: T[];
  onToggle: (value: T) => void;
  hint?: React.ReactNode;
}) {
  const id = useId();
  return (
    <div role="group" aria-labelledby={id}>
      <p id={id} className={styles.fieldLabel}>{label}</p>
      <div className={styles.chips}>
        {options.map(o => (
          <button key={o.value} type="button" aria-pressed={selected.includes(o.value)} onClick={() => onToggle(o.value)}>{o.label}</button>
        ))}
      </div>
      {hint && <p className={styles.fieldHint}>{hint}</p>}
    </div>
  );
}
