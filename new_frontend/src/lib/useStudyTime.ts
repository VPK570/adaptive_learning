import { useEffect } from 'react';
import { analyticsApi } from './api/analytics';
import type { StudyActivity } from './api/types';

const REPORT_EVERY_S = 30; // the server counts at most 60 seconds per report
/** Reading an answer or thinking about a question needs no input for a while. */
const IDLE_AFTER_MS = 2 * 60_000;
const INPUT = ['pointerdown', 'pointermove', 'keydown', 'wheel', 'scroll', 'touchstart'] as const;

/**
 * Counts the time spent on this page towards a course while `course` is set. Stops while the tab is
 * hidden or nothing has been touched for two minutes. Two open tabs are sorted out by the server.
 */
export function useStudyTime(course: string | null | undefined, activity: StudyActivity) {
  useEffect(() => {
    if (!course) return;
    let lastInput = Date.now();
    let lastTick = Date.now();
    let activeMs = 0;

    const count = () => {
      const now = Date.now();
      // Ticks come every second. A much longer gap means the computer was asleep.
      if (now - lastTick < 5000 && now - lastInput < IDLE_AFTER_MS) activeMs += now - lastTick;
      lastTick = now;
    };
    const report = () => {
      const seconds = Math.floor(activeMs / 1000);
      if (seconds < 1) return;
      activeMs -= seconds * 1000;
      analyticsApi.reportStudyTime(course, activity, seconds);
    };
    const onInput = () => { lastInput = Date.now(); };
    const onVisibility = () => {
      if (document.hidden) {
        count();
        report();
      } else {
        lastTick = lastInput = Date.now();
      }
    };
    const timer = setInterval(() => {
      if (document.hidden) return;
      count();
      if (activeMs >= REPORT_EVERY_S * 1000) report();
    }, 1000);

    // Capture: scrolling inside a panel doesn't bubble.
    INPUT.forEach(name => window.addEventListener(name, onInput, { capture: true, passive: true }));
    document.addEventListener('visibilitychange', onVisibility);
    window.addEventListener('pagehide', report);
    return () => {
      clearInterval(timer);
      INPUT.forEach(name => window.removeEventListener(name, onInput, { capture: true }));
      document.removeEventListener('visibilitychange', onVisibility);
      window.removeEventListener('pagehide', report);
      if (!document.hidden) count();
      report();
    };
  }, [course, activity]);
}
