/**
 * Finding a quote in the text of a PDF page (#205). The quote comes from another PDF library, so spaces,
 * line breaks, hyphens, ligatures, accents and punctuation may all differ. Only letters and digits count.
 */

/** A place in a list of texts: which text, and the character in it. */
type Place = [text: number, offset: number];

const LETTER = /[\p{L}\p{N}]/u;
/** Shorter than this, a match must start and end where words do: "able to" is not in "table top". */
const SURE_LENGTH = 12;
const MIN_PART_WORDS = 4;

/** The letters and digits of a text, and where each one came from. */
function reduce(texts: string[]) {
  let key = '';
  const places: Place[] = [];
  texts.forEach((text, t) => {
    for (let i = 0; i < text.length;) {
      const char = String.fromCodePoint(text.codePointAt(i)!);
      // One character can become several: a ligature, or a letter with its accent.
      for (const part of char.normalize('NFKD').toLowerCase()) {
        if (!LETTER.test(part)) continue;
        key += part;
        for (let n = 0; n < part.length; n++) places.push([t, i]);
      }
      i += char.length;
    }
  });
  return { key, places };
}

const keyOf = (text: string) => reduce([text]).key;

function search(page: ReturnType<typeof reduce>, texts: string[], wanted: string): [Place, Place] | null {
  if (wanted.length < 3) return null;
  let first: [Place, Place] | null = null;
  for (let at = page.key.indexOf(wanted); at >= 0; at = page.key.indexOf(wanted, at + 1)) {
    const [from, to] = [page.places[at], page.places[at + wanted.length - 1]];
    const before = texts[from[0]][from[1] - 1] ?? ' ';
    const after = texts[to[0]][to[1] + 1] ?? ' ';
    if (!LETTER.test(before) && !LETTER.test(after)) return [from, to];
    first ??= [from, to];
  }
  return wanted.length >= SURE_LENGTH ? first : null;
}

/**
 * Where the quote starts and ends (its last character). When not all of it is there, the longest beginning or
 * end that is at least half of it: a quote can run on to the next page. Null when it isn't on the page.
 */
export function locateQuote(texts: string[], quote: string): [Place, Place] | null {
  const page = reduce(texts);
  const whole = search(page, texts, keyOf(quote));
  if (whole) return whole;
  const words = quote.split(/\s+/).filter(word => keyOf(word));
  for (let n = words.length - 1; n >= Math.max(MIN_PART_WORDS, words.length / 2); n--) {
    const part = search(page, texts, keyOf(words.slice(0, n).join(' '))) ?? search(page, texts, keyOf(words.slice(-n).join(' ')));
    if (part) return part;
  }
  return null;
}

/** The quote in the text layer of a page. */
export function findQuote(layer: HTMLElement, quote: string): Range | null {
  const walker = document.createTreeWalker(layer, NodeFilter.SHOW_TEXT);
  const nodes: Node[] = [];
  while (walker.nextNode()) nodes.push(walker.currentNode);
  const found = locateQuote(nodes.map(n => n.textContent ?? ''), quote);
  if (!found) return null;
  const [[from, start], [to, end]] = found;
  const range = document.createRange();
  range.setStart(nodes[from], start);
  range.setEnd(nodes[to], Math.min(end + 1, nodes[to].textContent!.length));
  return range;
}
