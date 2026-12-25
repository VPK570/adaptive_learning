import type { PageRect } from '@/lib/api/types';

const MAX_RECTS = 100; // the server's limit

export type PageSelection = { index: number; text: string; rects: PageRect[] };

type Box = { left: number; top: number; right: number; bottom: number };

/** The selected text without the line breaks and double spaces the PDF's layout adds. */
function rangeText(range: Range): string {
  const copy = range.cloneContents();
  copy.querySelectorAll('br').forEach(br => br.replaceWith('\n'));
  return (copy.textContent ?? '')
    .replace(/(\p{Ll})-\s*\n\s*(?=\p{Ll})/gu, '$1') // a word split over two lines
    .replace(/[^\S\n]+/g, ' ')
    .replace(/ ?\n[ \n]*/g, '\n')
    .trim();
}

/** One box per line of selected text, as fractions of the page. */
export function rangeRects(range: Range, page: DOMRect): PageRect[] {
  const lines: Box[] = [];
  const root = range.commonAncestorContainer;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let node: Node | null = root.nodeType === Node.TEXT_NODE ? root : walker.nextNode(); node; node = walker.nextNode()) {
    if (!range.intersectsNode(node) || !node.textContent?.trim()) continue;
    const piece = document.createRange();
    piece.setStart(node, node === range.startContainer ? range.startOffset : 0);
    piece.setEnd(node, node === range.endContainer ? range.endOffset : node.textContent.length);
    for (const box of piece.getClientRects()) {
      if (box.width < 1 || box.height < 1) continue;
      const line = lines.at(-1);
      const shared = line ? Math.min(line.bottom, box.bottom) - Math.max(line.top, box.top) : 0;
      const gap = line ? Math.max(box.left - line.right, line.left - box.right) : 0;
      if (line && shared > box.height / 2 && gap < box.height) {
        line.left = Math.min(line.left, box.left);
        line.top = Math.min(line.top, box.top);
        line.right = Math.max(line.right, box.right);
        line.bottom = Math.max(line.bottom, box.bottom);
      } else {
        lines.push({ left: box.left, top: box.top, right: box.right, bottom: box.bottom });
      }
    }
  }
  const fraction = (value: number) => Math.round(Math.min(1, Math.max(0, value)) * 10_000) / 10_000;
  return lines.slice(0, MAX_RECTS).map(line => {
    const left = fraction((line.left - page.left) / page.width);
    const top = fraction((line.top - page.top) / page.height);
    return [left, top, fraction((line.right - page.left) / page.width - left), fraction((line.bottom - page.top) / page.height - top)];
  });
}

/** What is selected on a page inside `root`. A selection over several pages counts for the first of them. */
export function readSelection(root: HTMLElement): PageSelection | null {
  const selection = window.getSelection();
  if (!selection || selection.isCollapsed || !selection.rangeCount) return null;
  const selected = selection.getRangeAt(0);
  if (!selected.intersectsNode(root)) return null;
  const pages = [...root.querySelectorAll<HTMLElement>('[data-page]')].sort((a, b) => Number(a.dataset.page) - Number(b.dataset.page));
  for (const page of pages) {
    const layer = page.querySelector('.textLayer');
    if (!layer || !selected.intersectsNode(layer)) continue;
    const range = document.createRange();
    range.selectNodeContents(layer);
    if (selected.compareBoundaryPoints(Range.START_TO_START, range) > 0) range.setStart(selected.startContainer, selected.startOffset);
    if (selected.compareBoundaryPoints(Range.END_TO_END, range) < 0) range.setEnd(selected.endContainer, selected.endOffset);
    const text = rangeText(range);
    const rects = text ? rangeRects(range, page.getBoundingClientRect()) : [];
    if (rects.length) return { index: Number(page.dataset.page), text, rects };
  }
  return null;
}
