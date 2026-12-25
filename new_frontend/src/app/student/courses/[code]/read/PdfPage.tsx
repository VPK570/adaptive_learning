"use client";

import React, { useEffect, useRef, useState } from 'react';
import type { RenderTask, TextLayer } from 'pdfjs-dist';
import { Button } from '@/app/components/ui';
import type { Highlight, PageRect } from '@/lib/api/types';
import { pdfErrorMessage, pdfjs } from '@/lib/pdf';
import { findQuote } from './findQuote';
import { rangeRects } from './selection';
import type { ReaderPage } from './usePdfPages';
import styles from './Reader.module.css';

/** Phones refuse larger canvases. */
const MAX_CANVAS_PIXELS = 16_000_000;

export type PageSize = { width: number; height: number };

const place = ([left, top, width, height]: PageRect): React.CSSProperties =>
  ({ left: `${left * 100}%`, top: `${top * 100}%`, width: `${width * 100}%`, height: `${height * 100}%` });

/** One page: the picture of it, the student's highlights, and the invisible text that can be selected. */
function PdfPage({ page, index, top, left, width, height, scale, highlights, quote, quoteRects, onSize, onText, onQuote, onHighlight }: {
  page: ReaderPage;
  index: number;
  top: number;
  left: number;
  width: number;
  height: number;
  /** Screen pixels per PDF unit. */
  scale: number;
  highlights: Highlight[];
  /** Lines to look for on this page and mark (#205). */
  quote?: string;
  /** Where they are, once found. */
  quoteRects?: PageRect[] | null;
  onSize: (index: number, size: PageSize) => void;
  /** Whether the page has text; a scan has none. */
  onText: (index: number, hasText: boolean) => void;
  /** Where the quote is; null when the page doesn't have it. */
  onQuote: (rects: PageRect[] | null) => void;
  onHighlight: (highlight: Highlight) => void;
}) {
  const canvasRef = useRef<HTMLDivElement>(null);
  const textRef = useRef<HTMLDivElement>(null);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const { pdf, number } = page;

  // The picture, drawn again when the zoom changes. The old one stays, stretched, until the new one is ready.
  useEffect(() => {
    let cancelled = false;
    let task: RenderTask | undefined;
    const draw = async () => {
      const source = await pdf.getPage(number);
      if (cancelled) return;
      const natural = source.getViewport({ scale: 1 });
      onSize(index, { width: natural.width, height: natural.height });
      const wanted = scale * (window.devicePixelRatio || 1);
      const viewport = source.getViewport({ scale: Math.min(wanted, Math.sqrt(MAX_CANVAS_PIXELS / (natural.width * natural.height))) });
      const canvas = document.createElement('canvas');
      canvas.width = Math.floor(viewport.width);
      canvas.height = Math.floor(viewport.height);
      task = source.render({ canvas, viewport });
      await task.promise;
      if (cancelled) return;
      canvasRef.current?.replaceChildren(canvas);
      setError('');
    };
    draw().catch(err => { if (!cancelled) setError(pdfErrorMessage(err)); });
    return () => {
      cancelled = true;
      task?.cancel();
    };
  }, [pdf, number, index, scale, attempt, onSize]);

  // The text. It follows the zoom through --total-scale-factor, so a selection survives zooming.
  useEffect(() => {
    let cancelled = false;
    let layer: TextLayer | undefined;
    const container = textRef.current;
    const write = async () => {
      const source = await pdf.getPage(number);
      const content = await source.getTextContent();
      if (cancelled || !container) return;
      onText(index, content.items.some(item => 'str' in item && item.str.trim() !== ''));
      const { TextLayer } = await pdfjs();
      if (cancelled) return;
      layer = new TextLayer({ textContentSource: content, container, viewport: source.getViewport({ scale: 1 }) });
      await layer.render();
      if (cancelled) return;
      // Catches a drag that leaves the text, which would otherwise select the whole page.
      const end = document.createElement('div');
      end.className = 'endOfContent';
      container.append(end);
      if (quote) {
        const found = findQuote(container, quote);
        const rects = found ? rangeRects(found, container.getBoundingClientRect()) : [];
        onQuote(rects.length ? rects : null);
      }
    };
    write().catch(() => { /* the page can still be read; drawing it reports what is wrong */ });
    return () => {
      cancelled = true;
      layer?.cancel();
      container?.replaceChildren();
    };
  }, [pdf, number, index, attempt, onText, quote, onQuote]);

  return (
    <div
      data-page={index}
      role="region"
      aria-label={`${page.document}, page ${number}`}
      className={styles.page}
      style={{ top, left, width, height, '--total-scale-factor': scale } as React.CSSProperties}
    >
      <div ref={canvasRef} className={styles.canvas} aria-hidden="true" />
      <div className={styles.marks}>
        {highlights.map(h => (
          <button key={h.id} type="button" className={styles.mark} aria-label={`Highlight: ${h.text.slice(0, 120)}`} onClick={() => onHighlight(h)}>
            {h.rects.map((rect, i) => <span key={i} style={place(rect)} />)}
          </button>
        ))}
        {quoteRects && <Quote rects={quoteRects} />}
      </div>
      <div ref={textRef} className="textLayer" />
      {error && (
        <div className={styles.pageError} role="alert">
          <p>{error}</p>
          <Button size="sm" onClick={() => { setError(''); setAttempt(n => n + 1); }}>Try again</Button>
        </div>
      )}
    </div>
  );
}

/** The lines an answer comes from: marked, with a bracket in the margin so they can't be taken for a highlight. */
function Quote({ rects }: { rects: PageRect[] }) {
  const top = Math.min(...rects.map(r => r[1]));
  const bottom = Math.max(...rects.map(r => r[1] + r[3]));
  const left = Math.min(...rects.map(r => r[0]));
  return (
    <div className={styles.quote} data-quote aria-hidden="true">
      {rects.map((rect, i) => <span key={i} style={{ ...place(rect), animationDelay: `${i * 180}ms` }} />)}
      <svg style={{ top: `${top * 100}%`, height: `${(bottom - top) * 100}%`, left: `${left * 100}%` }} viewBox="0 0 10 100" preserveAspectRatio="none">
        <path d="M9 1C3 2 6 20 5.500 38C5.200 46 4 49 1 50C4 51 5.200 55 5.500 63C6 81 3 98 9 99" />
      </svg>
    </div>
  );
}

export default React.memo(PdfPage);
