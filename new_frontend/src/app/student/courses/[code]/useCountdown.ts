import { useCallback, useSyncExternalStore } from 'react';

const subscribe = (onTick: () => void) => {
  const timer = setInterval(onTick, 500);
  return () => clearInterval(timer);
};
const never = () => () => {};

/** Whole seconds left until `until` (epoch ms); 0 when it has passed or is null. */
export function useCountdown(until: number | null): number {
  const left = useCallback(() => (until ? Math.max(0, Math.ceil((until - Date.now()) / 1000)) : 0), [until]);
  return useSyncExternalStore(until ? subscribe : never, left, () => 0);
}
