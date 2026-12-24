const DAY_MS = 86_400_000;

/** The server buckets everything by UTC day, so day keys (YYYY-MM-DD) here are UTC too. */
export const utcDay = (at = Date.now()) => new Date(at).toISOString().slice(0, 10);

/** Keys of the last `n` days, oldest first, today last. */
export const utcDays = (n: number) => Array.from({ length: n }, (_, i) => utcDay(Date.now() - (n - 1 - i) * DAY_MS));
