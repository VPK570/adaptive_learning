/**
 * The small drawings on the roadmap's board (#226). A unit gets one only when a word in its name or topics says so
 * plainly; otherwise there is none. Words with another meaning in another subject are left out ("cell", "heap").
 */
const WORDS = {
  diode: 'diodes?|rectifiers?|p-?n junctions?',
  transistor: 'transistors?|bjts?',
  resistor: 'resistors?|ohm[’\']?s law',
  capacitor: 'capacitors?|capacitance',
  amplifier: 'op-?amps?|(operational )?amplifiers?',
  gate: 'logic gates?|boolean algebra|combinational (logic|circuits?)',
  wave: 'waves?|waveforms?|oscillators?|sinusoid(s|al)?',
  matrix: 'matrix|matrices|determinants?|eigenvalues?',
  integral: 'integrals?|integration by parts',
  slope: 'derivatives?|differentiation|differential calculus',
  triangle: 'triangles?|trigonometry|trigonometric',
  dice: 'probability|probabilities|random variables?',
  vector: 'vectors?',
  atom: 'atoms?|atomic structure|bohr[’\']?s? model',
  ring: 'benzene|aromatic(ity)?|hydrocarbons?',
  flask: 'titrations?|chemical reactions?|chemical equilibrium',
  lens: 'lens|lenses|geometrical optics',
  magnet: 'magnets?|magnetic fields?|electromagnets?',
  pendulum: 'pendulums?|simple harmonic motion',
  tree: '(binary|search|spanning|avl|decision) trees?|trees',
  list: 'linked lists?',
  stack: 'stacks?',
  bars: 'sorting( algorithms?)?',
  nodes: 'graph theory|shortest paths?|graph traversal|neural networks?',
  table: 'databases?|sql|relational (model|algebra)',
} as const;
export type DoodleName = keyof typeof WORDS;

const RULES = Object.entries(WORDS).map(([name, words]) => [name as DoodleName, new RegExp(`(?<![\\p{L}\\p{N}])(?:${words})(?![\\p{L}\\p{N}])`, 'iu')] as const);

/** The name counts first, then the topics in their order. */
export function doodleFor(title: string, topics: string[]): DoodleName | null {
  for (const text of [title, ...topics]) {
    const rule = RULES.find(([, words]) => words.test(text));
    if (rule) return rule[0];
  }
  return null;
}
