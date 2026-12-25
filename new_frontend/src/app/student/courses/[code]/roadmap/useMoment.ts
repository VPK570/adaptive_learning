import { useCallback, useEffect, useLayoutEffect, useState } from 'react';
import type { Roadmap } from '@/lib/api/types';
import { changes, keep, loadSeen, remember, type Moment } from '@/lib/roadmapSeen';

/** Longer than any of the movements in Roadmap.module.css. */
const OVER_MS = 6000;

/**
 * What the student has just got done, to be played once (#226). It is found before the first paint, so the page never
 * shows the end first and then the movement towards it. In a tab in the background it waits until somebody looks.
 */
export function useMoment(data: Roadmap | undefined, key: string | null) {
  const [moment, setMoment] = useState<Moment | null>(null);

  useLayoutEffect(() => {
    if (!data || !key) return;
    const look = () => {
      if (document.visibilityState !== 'visible') return;
      // Read again every time: another tab may have shown it already.
      const before = loadSeen(key);
      const found = changes(before, data);
      keep(key, remember(before, data));
      if (found) setMoment(found);
    };
    look();
    document.addEventListener('visibilitychange', look);
    return () => document.removeEventListener('visibilitychange', look);
  }, [data, key]);

  // Afterwards it is gone, or hiding and showing a module would play it again.
  useEffect(() => {
    if (!moment) return;
    const timer = setTimeout(() => setMoment(null), OVER_MS);
    return () => clearTimeout(timer);
  }, [moment]);

  return [moment, useCallback(() => setMoment(null), [])] as const;
}
