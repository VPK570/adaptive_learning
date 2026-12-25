import type { PageRange, ReportReason, UnitEdit } from './api/types';

/** What can be wrong with a card or question (#209), in the words students pick and faculty read. */
export const REPORT_REASONS: { value: ReportReason; label: string }[] = [
  { value: 'wrong_answer', label: 'The answer is wrong' },
  { value: 'ambiguous', label: 'More than one answer is right' },
  { value: 'unclear', label: 'I can’t tell what it’s asking' },
  { value: 'not_in_notes', label: 'It isn’t in our notes' },
  { value: 'typo', label: 'There’s a typo, or it looks broken' },
  { value: 'other', label: 'Something else' },
];

/** Editing the units of a module (#198). Pages are handled as single pages, so ranges that touch join up. */
type PageSet = Map<string, Set<number>>;

function toSet(ranges: PageRange[]): PageSet {
  const pages: PageSet = new Map();
  for (const { document, first, last } of ranges) {
    const set = pages.get(document) ?? new Set();
    for (let page = first; page <= last; page++) set.add(page);
    pages.set(document, set);
  }
  return pages;
}

function toRanges(pages: PageSet): PageRange[] {
  const out: PageRange[] = [];
  for (const [document, set] of pages) {
    let range: PageRange | undefined;
    for (const page of [...set].sort((a, b) => a - b)) {
      if (range && page === range.last + 1) range.last = page;
      else out.push(range = { document, first: page, last: page });
    }
  }
  return out;
}

export const addPages = (to: PageRange[], added: PageRange[]) => toRanges(toSet([...to, ...added]));

function removePages(from: PageRange[], removed: PageRange[]): PageRange[] {
  const pages = toSet(from);
  for (const [document, set] of toSet(removed)) set.forEach(page => pages.get(document)?.delete(page));
  return toRanges(pages);
}

type TopicPages = Record<string, PageRange[]>;
const pagesOf = (topics: string[], topicPages: TopicPages) => topics.flatMap(t => topicPages[t] ?? []);

/** The unit without a topic and the pages only that topic is on. Pages corrected by hand stay. */
function without(unit: UnitEdit, topic: string, topicPages: TopicPages): UnitEdit {
  const topics = unit.topics.filter(t => t !== topic);
  const own = removePages(topicPages[topic] ?? [], pagesOf(topics, topicPages));
  return { ...unit, topics, pages: removePages(unit.pages, own) };
}

/** Put a topic in the unit at `to`, or in a new unit after the one it was in. A unit left without topics goes. */
export function moveTopic(units: UnitEdit[], topic: string, to: number | 'new', topicPages: TopicPages): UnitEdit[] {
  const from = units.findIndex(u => u.topics.includes(topic));
  const pages = topicPages[topic] ?? [];
  const next = units.map((u, i) => {
    if (i === to) return { ...u, topics: [...u.topics, topic], pages: addPages(u.pages, pages) };
    return i === from ? without(u, topic, topicPages) : u;
  });
  if (to === 'new') next.splice(from < 0 ? next.length : from + 1, 0, { id: null, title: topic, topics: [topic], pages });
  return next.filter(u => u.topics.length > 0);
}

/** Join a unit with the one after it. It keeps its own name. */
export function mergeWithNext(units: UnitEdit[], index: number): UnitEdit[] {
  const [a, b] = [units[index], units[index + 1]];
  // The one that exists is kept, or its progress would have to be copied for nothing.
  const merged = { ...a, id: a.id ?? b.id, topics: [...a.topics, ...b.topics], pages: addPages(a.pages, b.pages) };
  return units.toSpliced(index, 2, merged);
}

export function swap(units: UnitEdit[], a: number, b: number): UnitEdit[] {
  const next = [...units];
  [next[a], next[b]] = [next[b], next[a]];
  return next;
}
