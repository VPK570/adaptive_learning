import { useSyncExternalStore } from 'react';

const subscribeOnline = (cb: () => void) => {
  window.addEventListener('online', cb);
  window.addEventListener('offline', cb);
  return () => {
    window.removeEventListener('online', cb);
    window.removeEventListener('offline', cb);
  };
};
const isOnline = () => navigator.onLine;

/** Whether the browser has a network connection. True during server rendering. */
export const useOnline = () => useSyncExternalStore(subscribeOnline, isOnline, () => true);
