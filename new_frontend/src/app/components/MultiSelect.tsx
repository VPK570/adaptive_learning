"use client";

import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { Check, ChevronDown, Search } from 'lucide-react';
import styles from './Picker.module.css';

export type MultiSelectOption = {
  value: string;
  label: string;
  /** Optional secondary line (e.g. subtopics). Also searched by the filter. */
  description?: string;
  /**
   * Heading the option is listed under (e.g. "Module 2: Kinematics"). Options sharing a group must
   * be adjacent in `options`. Searching a group's name shows all of its options.
   */
  group?: string;
};

export type MultiSelectProps = {
  /** Visible label rendered above the trigger. */
  label: string;
  options: MultiSelectOption[];
  /** Selected option values. */
  value: string[];
  onChange: (next: string[]) => void;
  /** Trigger text when nothing is selected. */
  placeholder?: string;
  searchPlaceholder?: string;
  /** Rendered instead of the trigger when `options` is empty (and not loading). */
  emptyState?: React.ReactNode;
  /** Shown inside the popup when the filter matches nothing. */
  noResultsText?: string;
  /** Noun used in the count, e.g. "topics" -> "3 of 12 topics selected". */
  itemNoun?: string;
  disabled?: boolean;
  loading?: boolean;
  /** Helper / error text below the trigger. */
  hint?: React.ReactNode;
  invalid?: boolean;
  id?: string;
};

const POPUP_MAX_HEIGHT = 360;

export default function MultiSelect({
  label,
  options,
  value,
  onChange,
  placeholder = 'Select…',
  searchPlaceholder = 'Search…',
  emptyState,
  noResultsText = 'No matches',
  itemNoun = 'items',
  disabled = false,
  loading = false,
  hint,
  invalid = false,
  id,
}: MultiSelectProps) {
  const autoId = useId();
  const baseId = id || `ms-${autoId.replace(/:/g, '')}`;
  const labelId = `${baseId}-label`;
  const listId = `${baseId}-list`;
  const hintId = `${baseId}-hint`;

  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const [dropUp, setDropUp] = useState(false);

  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLUListElement>(null);

  const selected = useMemo(() => new Set(value), [value]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return options;
    return options.filter(o =>
      [o.label, o.description || '', o.group || ''].some(t => t.toLowerCase().includes(q)),
    );
  }, [options, query]);

  // Adjacent options sharing a group render under one heading; keyboard indices stay flat.
  const runs = useMemo(() => {
    const out: { group?: string; items: { option: MultiSelectOption; index: number }[] }[] = [];
    filtered.forEach((option, index) => {
      const last = out[out.length - 1];
      if (last && option.group !== undefined && last.group === option.group) last.items.push({ option, index });
      else out.push({ group: option.group, items: [{ option, index }] });
    });
    return out;
  }, [filtered]);

  const close = useCallback((returnFocus = true) => {
    setOpen(false);
    setQuery('');
    if (returnFocus) triggerRef.current?.focus();
  }, []);

  const openPopup = useCallback(() => {
    if (disabled || loading) return;
    const rect = triggerRef.current?.getBoundingClientRect();
    if (rect) {
      const below = window.innerHeight - rect.bottom;
      const above = rect.top;
      setDropUp(below < POPUP_MAX_HEIGHT && above > below);
    }
    setActiveIndex(0);
    setOpen(true);
  }, [disabled, loading]);

  // Focus the search box when the popup opens.
  useEffect(() => {
    if (open) searchRef.current?.focus();
  }, [open]);

  // Close on outside click.
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (e: MouseEvent | TouchEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) close(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    document.addEventListener('touchstart', onPointerDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      document.removeEventListener('touchstart', onPointerDown);
    };
  }, [open, close]);

  // Keep the active option in range and scrolled into view.
  const clampedActive = filtered.length ? Math.min(activeIndex, filtered.length - 1) : -1;
  useEffect(() => {
    if (!open || clampedActive < 0) return;
    const el = listRef.current?.querySelector<HTMLElement>(`[data-index="${clampedActive}"]`);
    el?.scrollIntoView({ block: 'nearest' });
  }, [open, clampedActive]);

  const toggle = (val: string) => {
    if (selected.has(val)) onChange(value.filter(v => v !== val));
    else onChange([...value, val]);
  };

  const filteredValues = filtered.map(o => o.value);
  const allFilteredSelected = filteredValues.length > 0 && filteredValues.every(v => selected.has(v));

  const selectAll = () => {
    const next = [...value];
    for (const v of filteredValues) if (!selected.has(v)) next.push(v);
    onChange(next);
    searchRef.current?.focus();  // the button may disable itself, which would drop focus
  };

  const clear = () => {
    if (query.trim()) {
      const drop = new Set(filteredValues);
      onChange(value.filter(v => !drop.has(v)));
    } else {
      onChange([]);
    }
    searchRef.current?.focus();
  };

  // Tab moves through the popup (search, Select all, Clear); leaving it closes the popup.
  const onRootBlur = (e: React.FocusEvent) => {
    const next = e.relatedTarget as Node | null;
    if (open && next && !rootRef.current?.contains(next)) close(false);
  };

  const onPopupKeyDown = (e: React.KeyboardEvent) => {
    if (e.key !== 'Escape') return;
    e.preventDefault();
    e.stopPropagation();
    close(true);
  };

  const onSearchKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    switch (e.key) {
      case 'ArrowDown':
        e.preventDefault();
        setActiveIndex(i => (filtered.length ? (Math.min(i, filtered.length - 1) + 1) % filtered.length : 0));
        break;
      case 'ArrowUp':
        e.preventDefault();
        setActiveIndex(i => (filtered.length ? (Math.min(i, filtered.length - 1) - 1 + filtered.length) % filtered.length : 0));
        break;
      case 'Home':
        if (!query) { e.preventDefault(); setActiveIndex(0); }
        break;
      case 'End':
        if (!query) { e.preventDefault(); setActiveIndex(Math.max(0, filtered.length - 1)); }
        break;
      case 'Enter':
        e.preventDefault();
        if (clampedActive >= 0) toggle(filtered[clampedActive].value);
        break;
      default:
        break;
    }
  };

  const onTriggerKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      openPopup();
    }
  };

  const triggerText = loading
    ? 'Loading…'
    : value.length === 0
      ? placeholder
      : `${value.length} of ${options.length} ${itemNoun} selected`;

  const showEmpty = !loading && options.length === 0 && emptyState;

  return (
    <div className={styles.root} ref={rootRef} onBlur={onRootBlur}>
      <span id={labelId} className={styles.label}>{label}</span>

      {showEmpty ? (
        <div className={styles.emptyState}>{emptyState}</div>
      ) : (
        <>
          <button
            ref={triggerRef}
            type="button"
            className={`${styles.trigger} ${invalid ? styles.invalid : ''}`}
            aria-haspopup="listbox"
            aria-expanded={open}
            aria-controls={open ? listId : undefined}
            aria-labelledby={`${labelId} ${baseId}-value`}
            aria-describedby={hint ? hintId : undefined}
            disabled={disabled || loading}
            onClick={() => (open ? close(false) : openPopup())}
            onKeyDown={onTriggerKeyDown}
          >
            <span id={`${baseId}-value`} className={value.length ? styles.triggerValue : styles.triggerPlaceholder}>
              {triggerText}
            </span>
            <ChevronDown size={16} className={`${styles.chevron} ${open ? styles.chevronOpen : ''}`} aria-hidden="true" />
          </button>

          {open && (
            <div className={`${styles.popup} ${dropUp ? styles.dropUp : ''}`} onKeyDown={onPopupKeyDown}>
              <div className={styles.searchRow}>
                <Search size={16} className={styles.searchIcon} aria-hidden="true" />
                <input
                  ref={searchRef}
                  type="text"
                  className={styles.search}
                  placeholder={searchPlaceholder}
                  value={query}
                  onChange={e => { setQuery(e.target.value); setActiveIndex(0); }}
                  onKeyDown={onSearchKeyDown}
                  role="combobox"
                  aria-expanded="true"
                  aria-controls={listId}
                  aria-autocomplete="list"
                  aria-activedescendant={clampedActive >= 0 ? `${baseId}-opt-${clampedActive}` : undefined}
                  aria-label={`Filter ${label}`}
                />
              </div>

              <div className={styles.toolbar}>
                <span className={styles.count} aria-live="polite">
                  {value.length} selected
                </span>
                <div className={styles.toolbarActions}>
                  <button
                    type="button"
                    className={styles.toolbarBtn}
                    onClick={selectAll}
                    disabled={allFilteredSelected || filteredValues.length === 0}
                  >
                    {query.trim() ? `Select ${filteredValues.length} shown` : 'Select all'}
                  </button>
                  <button
                    type="button"
                    className={styles.toolbarBtn}
                    onClick={clear}
                    disabled={value.length === 0}
                  >
                    Clear
                  </button>
                </div>
              </div>

              <ul
                ref={listRef}
                id={listId}
                role="listbox"
                aria-multiselectable="true"
                aria-labelledby={labelId}
                className={styles.list}
              >
                {filtered.length === 0 ? (
                  <li className={styles.noResults} role="presentation">{noResultsText}</li>
                ) : (
                  runs.map(run => {
                    const rendered = run.items.map(({ option: o, index: i }) => {
                      const isSelected = selected.has(o.value);
                      return (
                        <li
                          key={o.value}
                          id={`${baseId}-opt-${i}`}
                          data-index={i}
                          role="option"
                          aria-selected={isSelected}
                          className={`${styles.option} ${i === clampedActive ? styles.optionActive : ''}`}
                          onMouseDown={e => e.preventDefault()}
                          onMouseEnter={() => setActiveIndex(i)}
                          onClick={() => { setActiveIndex(i); toggle(o.value); searchRef.current?.focus(); }}
                          title={o.label}
                        >
                          <span className={`${styles.checkbox} ${isSelected ? styles.checkboxOn : ''}`} aria-hidden="true">
                            {isSelected && <Check size={12} strokeWidth={3} />}
                          </span>
                          <span className={styles.optionText}>
                            <span className={styles.optionLabel}>{o.label}</span>
                            {o.description && <span className={styles.optionDesc}>{o.description}</span>}
                          </span>
                        </li>
                      );
                    });
                    if (run.group === undefined) return rendered;
                    const headingId = `${baseId}-grp-${run.items[0].index}`;
                    return (
                      <li key={`group-${run.items[0].index}`} role="none" className={styles.groupItem}>
                        <ul role="group" aria-labelledby={headingId}>
                          <li role="presentation" id={headingId} className={styles.groupLabel} title={run.group}>
                            {run.group}
                          </li>
                          {rendered}
                        </ul>
                      </li>
                    );
                  })
                )}
              </ul>
            </div>
          )}
        </>
      )}

      {hint && <div id={hintId} className={`${styles.hint} ${invalid ? styles.hintError : ''}`}>{hint}</div>}
    </div>
  );
}
