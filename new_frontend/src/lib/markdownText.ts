/** Text preparation for tutor answers: maths delimiters and inline citations. */

/** remark-math understands $…$ and $$…$$; rewrite the \(…\) and \[…\] forms models also emit.
 *  Code spans and fenced blocks are left untouched. */
export function normalizeMath(text: string) {
  return text
    .split(/(```[\s\S]*?(?:```|$)|`[^`\n]*`)/g)
    .map((part, i) => (i % 2 === 1 ? part : part
      .replace(/\\\[([\s\S]+?)\\\]/g, (_, m: string) => `\n$$\n${m.trim()}\n$$\n`)
      .replace(/\\\(([\s\S]+?)\\\)/g, (_, m: string) => `$${m.trim()}$`)))
    .join('');
}

/** Hide a citation that is still being streamed ("[Source: Lec…") until its bracket closes. */
export function dropOpenCitation(text: string) {
  return text.replace(/\s?\[(?:Source|Curriculum):[^\]\n]*$/i, '');
}

export type Citation = { title: string; page?: number };

/** "Lecture 3.pdf, Slide 5" -> title and page (same shape as backend/app/citation.py). */
export function parseCitation(body: string): Citation {
  const m = /^(.*?),\s*(?:Slide|Page|Unit)?\s*(\d+)$/i.exec(body.trim());
  return m ? { title: m[1].trim(), page: Number(m[2]) } : { title: body.trim() };
}

type MdNode = { type: string; value?: string; children?: MdNode[]; data?: Record<string, unknown> };

const SKIP = new Set(['link', 'linkReference', 'definition']);

function splitCitations(value: string): MdNode[] | null {
  const out: MdNode[] = [];
  let last = 0;
  for (const m of value.matchAll(/\[(Source|Curriculum):\s*([^\]]+)\]/gi)) {
    if (m.index > last) out.push({ type: 'text', value: value.slice(last, m.index) });
    const { title, page } = parseCitation(m[2]);
    out.push({
      // Rendered as <cite>; `emphasis` is only a node type remark-rehype already knows how to convert.
      type: 'emphasis',
      data: { hName: 'cite', hProperties: { dataTitle: title, dataPage: page != null ? String(page) : undefined } },
      children: [{ type: 'text', value: m[2].trim().replace(/,\s*(Slide|Page|Unit)(?=\s*\d+$)/i, label => label.toLowerCase()) }],
    });
    last = m.index + m[0].length;
  }
  if (!out.length) return null;
  if (last < value.length) out.push({ type: 'text', value: value.slice(last) });
  return out;
}

/** Remark plugin: turn "[Source: title, Slide N]" in prose (never in code or maths) into <cite>. */
export function remarkCitations() {
  const walk = (node: MdNode) => {
    if (!node.children || SKIP.has(node.type)) return;
    node.children = node.children.flatMap(child => {
      if (child.type === 'text' && child.value) return splitCitations(child.value) ?? [child];
      walk(child);
      return [child];
    });
  };
  return (tree: unknown) => walk(tree as MdNode);
}

/**
 * Remark plugin (after remark-math): a full stop or comma after inline maths joins the formula.
 * Browsers may break the line after a formula, which left the punctuation starting the next line.
 */
export function remarkMathPunctuation() {
  const walk = (node: MdNode) => {
    node.children?.forEach((child, i, all) => {
      const next = all[i + 1];
      const tex = (child.data?.hChildren as { value?: string }[] | undefined)?.[0];
      const mark = child.type === 'inlineMath' && next?.type === 'text' && /^[.,;:!?)]+/.exec(next.value ?? '');
      if (mark && tex?.value) {
        tex.value += `\\text{${mark[0]}}`;
        next.value = next.value!.slice(mark[0].length);
      }
      walk(child);
    });
  };
  return (tree: unknown) => walk(tree as MdNode);
}
