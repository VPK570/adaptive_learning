'use client';

import { createContext, useCallback, useContext, useEffect, useMemo, useSyncExternalStore, type ReactNode } from 'react';

/** What the person picked. 'system' follows the device and keeps following it. */
export type ThemeChoice = 'system' | 'light' | 'dark';

const KEY = 'theme';
const DARK_QUERY = '(prefers-color-scheme: dark)';
const CHANGED = 'vbook:theme';

/** Storage can throw when cookies are blocked; the choice then lasts until the page is closed. */
let fallback: ThemeChoice = 'system';
function readChoice(): ThemeChoice {
  try {
    const v = localStorage.getItem(KEY);
    return v === 'light' || v === 'dark' ? v : 'system';
  } catch {
    return fallback;
  }
}

function apply() {
  const choice = readChoice();
  const dark = choice === 'dark' || (choice === 'system' && window.matchMedia(DARK_QUERY).matches);
  document.documentElement.classList.toggle('dark', dark);
}

function subscribe(notify: () => void) {
  const mql = window.matchMedia(DARK_QUERY);
  const onChange = () => { apply(); notify(); };
  mql.addEventListener('change', onChange);
  window.addEventListener('storage', onChange); // picked in another tab
  window.addEventListener(CHANGED, onChange);
  return () => {
    mql.removeEventListener('change', onChange);
    window.removeEventListener('storage', onChange);
    window.removeEventListener(CHANGED, onChange);
  };
}

const ThemeContext = createContext<{ choice: ThemeChoice; setChoice: (c: ThemeChoice) => void }>({
  choice: 'system',
  setChoice: () => {},
});

export function ThemeProvider({ children }: { children: ReactNode }) {
  const choice = useSyncExternalStore(subscribe, readChoice, () => 'system' as const);
  useEffect(apply, [choice]);

  const setChoice = useCallback((next: ThemeChoice) => {
    fallback = next;
    try {
      if (next === 'system') localStorage.removeItem(KEY);
      else localStorage.setItem(KEY, next);
    } catch { /* see readChoice */ }
    window.dispatchEvent(new Event(CHANGED));
  }, []);

  const value = useMemo(() => ({ choice, setChoice }), [choice, setChoice]);
  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export const useTheme = () => useContext(ThemeContext);
