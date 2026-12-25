"use client";

import React, { useCallback, useEffect, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Highlighter, MessageCircle, Trash2 } from 'lucide-react';
import type { Highlight, PageRect, Passage } from '@/lib/api/types';
import { MAX_PASSAGE_LENGTH } from '@/lib/study';
import PdfPage, { type PageSize } from './PdfPage';
import { readSelection, type PageSelection } from './selection';
import type { ReaderPage } from './usePdfPages';
import styles from './Reader.module.css';

const GAP = 16;
/** Pages wider than this are harder to read, not easier. Zooming in goes past it. */
const MAX_FIT_WIDTH = 900;
/** The selection moves many times while it is being made. */
const SELECTION_PAUSE_MS = 250;
const MENU_WIDTH = 260;
const MENU_HEIGHT = 56;
const NO_HIGHLIGHTS: Highlight[] = [];

export type Marked = Passage & { rects: PageRect[] };
export type PagesHandle = { goTo: (index: number) => void };

type Menu = { index: number; rects: PageRect[]; selection?: PageSelection; highlight?: Highlight };

/**
 * The scrolling pages. Only those near the screen exist; the others are empty space of the right height.
 * The place being read is kept as "page and how far down it", so it survives zooming and resizing.
 */
export default function PdfPages({ ref, pages, firstSize, start, zoom, highlights, quote, onCurrent, onScan, onQuote, onAsk, onSave, onDelete }: {
  ref: React.Ref<PagesHandle>;
  pages: ReaderPage[];
  firstSize: PageSize;
  /** Index of the page to open at. */
  start: number;
  /** 1 fits the width of the screen. */
  zoom: number;
  highlights: Highlight[];
  /** Lines to mark on the page `index`, and to scroll to when the pages open there (#205). */
  quote?: { index: number; text: string };
  onCurrent: (index: number) => void;
  /** The page being read has no text to select (or has some after all). */
  onScan: (isScan: boolean) => void;
  /** Whether the quote is on its page. */
  onQuote?: (found: boolean) => void;
  /** Left out, the pages are only for looking at: selecting text offers nothing. */
  onAsk?: (marked: Marked) => void;
  onSave?: (marked: Marked) => void;
  onDelete?: (highlight: Highlight) => void;
}) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const anchorRef = useRef({ index: start, fraction: 0 });
  const [view, setView] = useState({ width: 0, height: 0 });
  const [near, setNear] = useState({ from: start, to: start });
  const [current, setCurrent] = useState(start);
  const [sizes, setSizes] = useState<Record<number, PageSize>>({});
  const [hasText, setHasText] = useState<Record<number, boolean>>({});
  const [menu, setMenu] = useState<Menu | null>(null);
  const [quoteRects, setQuoteRects] = useState<PageRect[] | null>(null);
  const shownQuote = useRef(false);

  const margin = view.width < 640 ? 8 : 24;
  const width = Math.max(0, Math.floor(Math.min(view.width - 2 * margin, MAX_FIT_WIDTH) * zoom));
  const left = Math.max(margin, (view.width - width) / 2);

  const { tops, heights, total } = useMemo(() => {
    const heights = pages.map((_, i) => {
      const size = sizes[i] ?? firstSize;
      return width * (size.height / size.width);
    });
    const tops: number[] = [];
    let y = GAP;
    for (const height of heights) {
      tops.push(y);
      y += height + GAP;
    }
    return { tops, heights, total: y };
  }, [pages, sizes, firstSize, width]);

  /** Follows the scroll position: the place being read, and which pages must exist. */
  const follow = useCallback(() => {
    const el = scrollRef.current;
    if (!el || !width) return;
    const at = (y: number) => Math.max(0, tops.findLastIndex(top => top <= y));
    const index = at(el.scrollTop);
    anchorRef.current = { index, fraction: (el.scrollTop - tops[index]) / heights[index] };
    const from = at(el.scrollTop - el.clientHeight);
    const to = at(el.scrollTop + 2 * el.clientHeight);
    setNear(prev => (prev.from === from && prev.to === to ? prev : { from, to }));
    // The page that covers the upper part of the screen; at the very end, the last one.
    const atEnd = el.scrollTop > 0 && el.scrollTop + el.clientHeight >= el.scrollHeight - 2;
    setCurrent(atEnd ? pages.length - 1 : at(el.scrollTop + el.clientHeight / 3));
  }, [tops, heights, width, pages.length]);

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const observer = new ResizeObserver(() => {
      // Zero while hidden: keep the last layout, so the place is still there afterwards.
      if (el.clientWidth) setView({ width: el.clientWidth, height: el.clientHeight });
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  // Pages changed size (zoom, chat opened, real size known): go back to the same place on the same page.
  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (!el || !width) return;
    const { index, fraction } = anchorRef.current;
    el.scrollTop = tops[index] + fraction * heights[index];
    el.scrollLeft = (el.scrollWidth - el.clientWidth) / 2;
    follow();
  }, [tops, heights, width, follow]);

  const onFound = useCallback((rects: PageRect[] | null) => {
    setQuoteRects(rects);
    onQuote?.(!!rects);
  }, [onQuote]);
  // Once: after that the student is reading.
  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (!el || !quote || !quoteRects || shownQuote.current) return;
    shownQuote.current = true;
    if (quote.index === start) el.scrollTop = tops[start] + quoteRects[0][1] * heights[start] - el.clientHeight / 3;
  }, [quote, quoteRects, start, tops, heights]);

  useImperativeHandle(ref, () => ({
    goTo: index => {
      if (scrollRef.current && tops[index] !== undefined) scrollRef.current.scrollTop = tops[index] - GAP / 2;
    },
  }), [tops]);

  useEffect(() => onCurrent(current), [current, onCurrent]);
  const scan = hasText[current] === false;
  useEffect(() => onScan(scan), [scan, onScan]);

  const onSize = useCallback((index: number, size: PageSize) => {
    setSizes(prev => (prev[index]?.width === size.width && prev[index]?.height === size.height ? prev : { ...prev, [index]: size }));
  }, []);
  const onText = useCallback((index: number, found: boolean) => {
    setHasText(prev => (prev[index] === found ? prev : { ...prev, [index]: found }));
  }, []);
  const openHighlight = useCallback((highlight: Highlight) => {
    const index = pages.findIndex(p => p.document === highlight.document && p.number === highlight.page);
    setMenu({ index, rects: highlight.rects, highlight });
  }, [pages]);

  // Offer Ask once the selection has settled. Works for mouse, touch handles and keyboard alike.
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    let pressed = false;
    const settle = () => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        if (pressed || !contentRef.current) return;
        const selection = readSelection(contentRef.current);
        if (selection) setMenu({ index: selection.index, rects: selection.rects, selection });
        else setMenu(prev => (prev?.selection ? null : prev));
      }, SELECTION_PAUSE_MS);
    };
    const down = (e: PointerEvent) => {
      pressed = true;
      if ((e.target as Element).closest?.(`.${styles.menu}`)) return;
      setMenu(prev => (prev?.highlight ? null : prev));
      if (contentRef.current?.contains(e.target as Node)) contentRef.current.classList.add(styles.selecting);
    };
    const up = () => {
      pressed = false;
      contentRef.current?.classList.remove(styles.selecting);
      settle();
    };
    document.addEventListener('selectionchange', settle);
    window.addEventListener('pointerdown', down, true);
    window.addEventListener('pointerup', up, true);
    window.addEventListener('pointercancel', up, true);
    return () => {
      clearTimeout(timer);
      document.removeEventListener('selectionchange', settle);
      window.removeEventListener('pointerdown', down, true);
      window.removeEventListener('pointerup', up, true);
      window.removeEventListener('pointercancel', up, true);
    };
  }, []);

  const byPage = useMemo(() => {
    const map = new Map<string, Highlight[]>();
    for (const h of highlights) {
      const key = `${h.page} ${h.document}`;
      map.set(key, [...(map.get(key) ?? []), h]);
    }
    return map;
  }, [highlights]);
  const onPage = (page: ReaderPage) => byPage.get(`${page.number} ${page.document}`) ?? NO_HIGHLIGHTS;

  /** The text lies over the highlights so that it can be selected; a click goes through to them here. */
  const onClick = (e: React.MouseEvent) => {
    const el = (e.target as Element).closest<HTMLElement>('[data-page]');
    if (!el || !window.getSelection()?.isCollapsed || (e.target as Element).closest('button')) return;
    const box = el.getBoundingClientRect();
    const x = (e.clientX - box.left) / box.width;
    const y = (e.clientY - box.top) / box.height;
    const hit = onPage(pages[Number(el.dataset.page)]).findLast(h => h.rects.some(([l, t, w, hgt]) => x >= l && x <= l + w && y >= t && y <= t + hgt));
    if (hit) openHighlight(hit);
  };

  const marked = (): Marked | null => {
    if (!menu) return null;
    const { document, number } = pages[menu.index];
    return { document, page: number, text: menu.highlight?.text ?? menu.selection!.text, rects: menu.rects };
  };
  const act = (action?: (m: Marked) => void) => {
    const what = marked();
    window.getSelection()?.removeAllRanges();
    setMenu(null);
    if (what) action?.(what);
  };

  /** Under the last line, or above the first when that would be off the screen. */
  const menuPlace = () => {
    const el = scrollRef.current;
    if (!menu || !el || menu.index < 0) return null;
    const last = menu.rects[menu.rects.length - 1];
    const y = (fraction: number) => tops[menu.index] + fraction * heights[menu.index];
    let top = y(last[1] + last[3]) + 8;
    if (top + MENU_HEIGHT > el.scrollTop + el.clientHeight) top = Math.max(y(menu.rects[0][1]) - MENU_HEIGHT - 8, el.scrollTop + 8);
    const middle = left + (last[0] + last[2] / 2) * width - MENU_WIDTH / 2;
    return { top, left: Math.min(Math.max(middle, el.scrollLeft + 8), el.scrollLeft + el.clientWidth - MENU_WIDTH - 8), width: MENU_WIDTH };
  };
  const tooLong = (menu?.selection?.text.length ?? 0) > MAX_PASSAGE_LENGTH;

  return (
    <div
      ref={scrollRef}
      className={styles.scroller}
      onScroll={follow}
      onKeyDown={e => {
        if (e.key !== 'Escape' || !menu) return;
        e.preventDefault();
        window.getSelection()?.removeAllRanges();
        setMenu(null);
      }}
      tabIndex={0}
      role="region"
      aria-label="Pages"
    >
      <div ref={contentRef} className={styles.content} style={{ height: total, width: width + 2 * margin }} onClick={onClick}>
        {width > 0 && pages.slice(near.from, near.to + 1).map((page, i) => {
          const index = near.from + i;
          return (
            <PdfPage
              key={page.key}
              page={page}
              index={index}
              top={tops[index]}
              left={left}
              width={width}
              height={heights[index]}
              scale={width / (sizes[index] ?? firstSize).width}
              highlights={onPage(page)}
              quote={quote?.index === index ? quote.text : undefined}
              quoteRects={quote?.index === index ? quoteRects : undefined}
              onSize={onSize}
              onText={onText}
              onQuote={onFound}
              onHighlight={openHighlight}
            />
          );
        })}
        {menu && onAsk && (
          // eslint-disable-next-line react-hooks/refs -- placed by where the page is scrolled to when it opens
          <div className={styles.menu} style={menuPlace() ?? { display: 'none' }} role="toolbar" aria-label={menu.highlight ? 'Highlight' : 'Selected text'}
            onMouseDown={e => e.preventDefault() /* keeps the selection */}>
            {tooLong ? (
              <p role="status">Select a shorter passage to ask about it (up to {MAX_PASSAGE_LENGTH.toLocaleString()} characters).</p>
            ) : (
              <>
                <button type="button" autoFocus={!!menu.highlight} onClick={() => act(onAsk)}><MessageCircle size={17} aria-hidden="true" />Ask</button>
                {menu.highlight
                  ? <button type="button" onClick={() => { const h = menu.highlight!; act(() => onDelete?.(h)); }}><Trash2 size={17} aria-hidden="true" />Delete</button>
                  : <button type="button" onClick={() => act(onSave)}><Highlighter size={17} aria-hidden="true" />Highlight</button>}
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
