/** Each course keeps one highlighter colour across the app, the way people colour-code their notes. */
const COLOURS = ['yellow', 'blue', 'pink', 'green', 'orange'] as const;
export type MarkerColour = (typeof COLOURS)[number];

/**
 * Colour of `code` among a person's courses. Goes by position in the sorted list, so neighbours never
 * share a colour until there are more courses than colours.
 */
export function markerFor(code: string, codes: string[]): MarkerColour {
  const i = [...new Set(codes)].sort().indexOf(code);
  return COLOURS[(i < 0 ? 0 : i) % COLOURS.length];
}

export const markerVar = (colour: MarkerColour) => `var(--mark-${colour})`;
