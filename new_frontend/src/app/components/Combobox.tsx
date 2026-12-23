"use client";

import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import { Check, ChevronDown, X } from 'lucide-react';
import styles from './Picker.module.css';

export interface ComboboxOption {
  /** Value passed to onChange. Must be unique and non-empty ('' is reserved for the "any" option). */
  value: string;
  /** Text shown in the list and in the input once picked. Defaults to `value`. */
  label?: string;
  /** Secondary line under the label (e.g. "Unit 3 · Apply"). Also searched when filtering. */
  description?: string;
  /**
   * Heading this option is listed under (e.g. "Module 2: Kinematics"). Options sharing a group must
   * be adjacent in `options`. Typing a group's name shows all of its options.
   */
  group?: string;
}

export interface ComboboxProps {
  /** Visible label, tied to the input with htmlFor. */
  label: string;
  /** Current value. '' means nothing picked / the "any" option. */
  value: string;
  onChange: (value: string) => void;
  options: ComboboxOption[];
  id?: string;
  placeholder?: string;
  /** Label of an extra first option whose value is ''. Pass false/undefined to hide it. */
  anyOptionLabel?: string | false;
  /** Allow free text that isn't in `options`. Typed text is sent to onChange as you type. */
  allowCustom?: boolean;
  maxLength?: number;
  /** Shown in the list when there are no options at all. */
  emptyMessage?: string;
  /** Shown in the list when the typed text matches nothing (and custom values aren't allowed). */
  noMatchMessage?: string;
  /** Short helper text under the input. */
  hint?: React.ReactNode;
  disabled?: boolean;
  className?: string;
  labelClassName?: string;
}

type Item =
  | { kind: 'any'; value: ''; label: string }
  | { kind: 'option'; value: string; label: string; description?: string; group?: string }
  | { kind: 'custom'; value: string; label: string };

/**
 * Accessible single-select combobox (WAI-ARIA 1.2 "combobox with listbox popup").
 * Opening shows every option; typing filters. Arrow keys / Enter / Escape / Tab work,
 * outside clicks close it, and an optional custom value can be typed.
 */
export default function Combobox({
  label,
  value,
  onChange,
  options,
  id,
  placeholder,
  anyOptionLabel,
  allowCustom = false,
  maxLength,
  emptyMessage = 'No options available.',
  noMatchMessage = 'No matches.',
  hint,
  disabled = false,
  className,
  labelClassName,
}: ComboboxProps) {
  const autoId = useId();
  const inputId = id || `cb-${autoId}`;
  const listId = `${inputId}-list`;
  const hintId = `${inputId}-hint`;

  const rootRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLUListElement>(null);

  const [open, setOpen] = useState(false);
  // While the user is typing, `query` is shown and used to filter; otherwise the picked value is shown.
  const [query, setQuery] = useState<string | null>(null);
  const [active, setActive] = useState(-1);

  const labelFor = (v: string) => (v === '' ? '' : options.find(o => o.value === v)?.label ?? v);
  const inputText = query ?? labelFor(value);

  const items: Item[] = useMemo(() => {
    const q = (query ?? '').trim().toLowerCase();
    const list: Item[] = [];
    if (anyOptionLabel && !q) list.push({ kind: 'any', value: '', label: anyOptionLabel });
    for (const o of options) {
      const lbl = o.label ?? o.value;
      if (q && ![lbl, o.description ?? '', o.group ?? ''].some(t => t.toLowerCase().includes(q))) continue;
      list.push({ kind: 'option', value: o.value, label: lbl, description: o.description, group: o.group });
    }
    const typed = (query ?? '').trim();
    if (allowCustom && typed && !options.some(o => (o.label ?? o.value).toLowerCase() === typed.toLowerCase())) {
      list.push({ kind: 'custom', value: typed, label: typed });
    }
    return list;
  }, [query, options, anyOptionLabel, allowCustom]);

  const close = () => {
    setOpen(false);
    setActive(-1);
    if (query !== null) {
      const typed = query.trim();
      // Typing an option's exact label picks that option (its value), not free text.
      const exact = typed
        ? options.find(o => (o.label ?? o.value).toLowerCase() === typed.toLowerCase())
        : undefined;
      if (!typed && anyOptionLabel !== undefined && anyOptionLabel !== false) onChange('');
      else if (!typed && allowCustom) onChange('');
      else if (allowCustom && exact) { if (exact.value !== value) onChange(exact.value); }
      else if (allowCustom && typed !== value) onChange(typed);
      setQuery(null);
    }
  };

  const openList = () => {
    if (disabled) return;
    setOpen(true);
    const idx = items.findIndex(it => it.kind !== 'custom' && it.value === value);
    setActive(idx >= 0 ? idx : items.length ? 0 : -1);
  };

  const pick = (item: Item) => {
    onChange(item.value);
    setQuery(null);
    setOpen(false);
    setActive(-1);
  };

  // Close on outside click. Uses a ref to the latest close() so the listener never goes stale.
  const closeRef = useRef(close);
  useEffect(() => { closeRef.current = close; });
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent | TouchEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) closeRef.current();
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('touchstart', onDown);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('touchstart', onDown);
    };
  }, [open]);

  // Keep the highlighted option visible while arrowing through a long list.
  useEffect(() => {
    if (!open || active < 0) return;
    const el = listRef.current?.querySelector<HTMLElement>(`[data-index="${active}"]`);
    el?.scrollIntoView({ block: 'nearest' });
  }, [active, open]);

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.nativeEvent.isComposing) return;
    switch (e.key) {
      case 'ArrowDown':
        e.preventDefault();
        if (!open) { openList(); return; }
        setActive(i => (items.length ? (i + 1) % items.length : -1));
        break;
      case 'ArrowUp':
        e.preventDefault();
        if (!open) { openList(); return; }
        setActive(i => (items.length ? (i <= 0 ? items.length - 1 : i - 1) : -1));
        break;
      case 'Home':
        // While typing, Home/End move the text cursor as in any input.
        if (open && items.length && query === null) { e.preventDefault(); setActive(0); }
        break;
      case 'End':
        if (open && items.length && query === null) { e.preventDefault(); setActive(items.length - 1); }
        break;
      case 'Enter':
        if (open) {
          e.preventDefault();
          if (active >= 0 && items[active]) pick(items[active]);
          else close();
        }
        break;
      case 'Escape':
        if (open) {
          e.preventDefault();
          e.stopPropagation();
          // Escape abandons typing when free text isn't allowed.
          if (!allowCustom) setQuery(null);
          setOpen(false);
          setActive(-1);
        }
        break;
      case 'Tab':
        if (open) close();
        break;
    }
  };

  const handleInput = (e: React.ChangeEvent<HTMLInputElement>) => {
    const text = e.target.value;
    setQuery(text);
    setOpen(true);
    setActive(text.trim() ? 0 : -1);
    if (allowCustom) onChange(text.trim());
  };

  const clear = () => {
    onChange('');
    setQuery(null);
    setActive(-1);
    inputRef.current?.focus();
  };

  // Adjacent items sharing a group render under one heading; keyboard indices stay flat.
  const runs = useMemo(() => {
    const out: { group?: string; items: { item: Item; index: number }[] }[] = [];
    items.forEach((item, index) => {
      const group = item.kind === 'option' ? item.group : undefined;
      const last = out[out.length - 1];
      if (last && last.group === group && group !== undefined) last.items.push({ item, index });
      else out.push({ group, items: [{ item, index }] });
    });
    return out;
  }, [items]);

  const activeId = open && active >= 0 && items[active] ? `${inputId}-opt-${active}` : undefined;
  const showClear = !disabled && (value !== '' || (query ?? '') !== '');

  return (
    <div ref={rootRef} className={`${styles.root} ${className ?? ''}`}>
      <label htmlFor={inputId} className={labelClassName ?? styles.label}>{label}</label>
      <div className={styles.control}>
        <input
          ref={inputRef}
          id={inputId}
          type="text"
          role="combobox"
          aria-expanded={open}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={activeId}
          aria-describedby={hint ? hintId : undefined}
          autoComplete="off"
          spellCheck={false}
          className={styles.input}
          value={inputText}
          placeholder={placeholder}
          maxLength={maxLength}
          disabled={disabled}
          title={inputText || undefined}
          onChange={handleInput}
          onClick={() => { if (!open) openList(); }}
          onKeyDown={handleKeyDown}
        />
        <span className={styles.actions}>
        {showClear && (
          <button type="button" className={styles.iconBtn} onClick={clear} aria-label={`Clear ${label}`} tabIndex={-1}>
            <X size={16} />
          </button>
        )}
        <button
          type="button"
          className={styles.iconBtn}
          tabIndex={-1}
          aria-label={open ? `Close ${label} options` : `Show ${label} options`}
          disabled={disabled}
          onMouseDown={e => e.preventDefault()}
          onClick={() => { if (open) close(); else { openList(); inputRef.current?.focus(); } }}
        >
          <ChevronDown size={16} className={open ? styles.chevronOpen : undefined} />
        </button>
        </span>
      </div>
      {hint && <p id={hintId} className={styles.hint}>{hint}</p>}
      <ul ref={listRef} id={listId} role="listbox" aria-label={label} className={styles.list} hidden={!open}>
        {open && items.length === 0 && (
          <li className={styles.empty} role="presentation">
            {options.length === 0 ? emptyMessage : noMatchMessage}
          </li>
        )}
        {open && runs.map(run => {
          const rendered = run.items.map(({ item, index: i }) => {
            const selected = item.kind !== 'custom' && item.value === value && query === null;
            return (
              <li
                key={`${item.kind}-${item.value}`}
                id={`${inputId}-opt-${i}`}
                data-index={i}
                role="option"
                aria-selected={selected}
                className={`${styles.option} ${i === active ? styles.optionActive : ''} ${selected ? styles.optionSelected : ''}`}
                onMouseDown={e => e.preventDefault()}
                onMouseMove={() => { if (active !== i) setActive(i); }}
                onClick={() => pick(item)}
              >
                <span className={styles.optionText}>
                  <span className={styles.optionLabel} title={item.label}>
                    {item.kind === 'custom' ? <>Use &ldquo;{item.label}&rdquo;</> : item.label}
                  </span>
                  {item.kind === 'option' && item.description && (
                    <span className={styles.optionDesc} title={item.description}>{item.description}</span>
                  )}
                  {item.kind === 'custom' && <span className={styles.optionDesc}>Custom topic</span>}
                </span>
                {selected && <Check size={16} className={styles.check} aria-hidden="true" />}
              </li>
            );
          });
          if (run.group === undefined) return rendered;
          const headingId = `${inputId}-grp-${run.items[0].index}`;
          return (
            <li key={`group-${run.items[0].index}`} role="none" className={styles.groupItem}>
              <ul role="group" aria-labelledby={headingId}>
                <li role="presentation" id={headingId} className={styles.groupLabel} title={run.group}>{run.group}</li>
                {rendered}
              </ul>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
