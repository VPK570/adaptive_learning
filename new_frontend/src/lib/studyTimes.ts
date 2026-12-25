import { duration } from './study';

const hours = (minutes: number) => {
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return h ? (m ? `${h} h ${m} min` : `${h} h`) : `${m} min`;
};

/**
 * The times of the parts and their total in words, so that what is shown adds up (#222). Under an hour they are
 * exact to the second. From there on they are whole minutes: the ones that were cut off the most are rounded
 * up until the parts make the total. A part that would be zero is "under 1 min".
 */
export function studyTimes(seconds: number[]): { total: string; parts: string[] } {
  const sum = seconds.reduce((a, b) => a + b, 0);
  if (sum < 3600) return { total: duration(sum), parts: seconds.map(duration) };
  const total = Math.floor(sum / 60);
  const minutes = seconds.map(s => Math.floor(s / 60));
  const cut = seconds.map((s, i) => ({ i, left: s % 60 })).sort((a, b) => b.left - a.left || a.i - b.i);
  for (const { i } of cut.slice(0, total - minutes.reduce((a, b) => a + b, 0))) minutes[i] += 1;
  return { total: hours(total), parts: minutes.map(m => (m ? hours(m) : 'under 1 min')) };
}

export interface Arc { /** Position of its part; null for the rest of them together. */ index: number | null; from: number; to: number }

const MOST = 5; // with more than this many parts, the smallest ones share one arc
const LEAST = 0.05; // narrower than this has no room for its number

/** The ring as fractions of the circle, clockwise from the top. `parts` are sorted, largest first. `stretched`: small ones are drawn wider than they are. */
export function ringArcs(parts: number[]): { arcs: Arc[]; stretched: boolean } {
  const sum = parts.reduce((a, b) => a + b, 0);
  if (!sum) return { arcs: [], stretched: false };
  const alone = parts.length > MOST + 1 ? MOST : parts.length;
  const shares: { index: number | null; share: number }[] = parts.slice(0, alone).map((p, index) => ({ index, share: p / sum }));
  if (alone < parts.length) shares.push({ index: null, share: parts.slice(alone).reduce((a, b) => a + b, 0) / sum });
  const small = shares.filter(s => s.share < LEAST);
  const room = 1 - small.length * LEAST;
  const big = shares.reduce((a, s) => a + (s.share < LEAST ? 0 : s.share), 0);
  let at = 0;
  const arcs = shares.map(({ index, share }) => {
    const from = at;
    at += share < LEAST ? LEAST : (share / big) * room;
    return { index, from, to: at };
  });
  return { arcs, stretched: small.length > 0 };
}
