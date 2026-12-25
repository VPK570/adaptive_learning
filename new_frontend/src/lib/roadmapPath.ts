/** The chalk line through the stops of a module (#226). All numbers are pixels in the box around the stops. */
export interface Spot { x: number; y: number; /** Half of its height: the line keeps clear of it. */ r: number }

const CLEAR = 7;
/** The same small shake of the hand for the same place, every time: between -1 and 1. */
const shake = (n: number) => {
  const x = Math.sin(n * 127.1 + 11.7) * 43758.5453;
  return 2 * (x - Math.floor(x)) - 1;
};
const at = (x: number, y: number) => `${x.toFixed(1)} ${y.toFixed(1)}`;

/**
 * From the bottom of one stop to the top of the next. It leaves and arrives upright and crosses over halfway, between
 * the names next to the stops. Stops right below each other get a slight bend. `hand` gives a second stroke its own shake.
 */
export function road(from: Spot, to: Spot, n: number, hand = 0): string {
  const s = (k: number) => shake(n * 7 + k + hand * 31);
  const [x1, y1] = [from.x + 2 * s(1), from.y + from.r + CLEAR];
  const [x2, y2] = [to.x + 2 * s(2), Math.max(to.y - to.r - CLEAR, y1 + 1)];
  const pull = (y2 - y1) * 0.78;
  const bend = Math.abs(x2 - x1) < 40 ? 22 * (n % 2 ? 1 : -1) : 0;
  return `M${at(x1, y1)}C${at(x1 + bend + 9 * s(3), y1 + pull + 6 * s(5))} ${at(x2 - bend + 9 * s(4), y2 - pull + 6 * s(6))} ${at(x2, y2)}`;
}

/** One road less than there are stops. */
export const roads = (spots: Spot[], hand = 0) => spots.slice(1).map((to, i) => road(spots[i], to, i, hand));

/** The three parts of the ring around a stop, clockwise from the top, in a box of 100. No part is a perfect arc. */
export const RING = [0, 1, 2].map(i => {
  const point = (turn: number, r: number) => {
    const a = 2 * Math.PI * turn - Math.PI / 2;
    return `${(50 + r * Math.cos(a)).toFixed(2)} ${(50 + r * Math.sin(a)).toFixed(2)}`;
  };
  const [from, to] = [i / 3 + 0.026, (i + 1) / 3 - 0.026];
  return `M${point(from, 44 + [0.8, -0.9, 0.4][i])}A44.5 43.6 0 0 1 ${point((from + to) / 2, 44.4)}A43.6 44.8 0 0 1 ${point(to, 44 + [-0.8, 0.9, 1][i])}`;
});
