"use client";

import React, { use, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronDown, ChevronLeft, ChevronUp, MessageCircle, Minus, Plus } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import { useToast } from '@/app/components/ToastContext';
import { Button, ButtonLink, Empty, Loading, Notice } from '@/app/components/ui';
import { coursesApi } from '@/lib/api/courses';
import { readerApi } from '@/lib/api/reader';
import { roadmapApi } from '@/lib/api/roadmap';
import type { Highlight, Passage } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { courseHref, rememberCourse, roadmapHref, roadmapQuery, setUrlParams } from '@/lib/queries';
import { refreshRewards } from '@/lib/rewards';
import { usePageTitle } from '@/lib/usePageTitle';
import { useStudyTime } from '@/lib/useStudyTime';
import PdfPages, { type Marked, type PagesHandle } from './PdfPages';
import SideChat from './SideChat';
import { usePdfPages, type Part } from './usePdfPages';
import styles from './Reader.module.css';

const ZOOMS = [0.5, 0.75, 1, 1.25, 1.5, 2, 3];
/** Below this the chat covers the pages. Same as in Reader.module.css. */
const NARROW = '(max-width: 1100px)';

const pageParam = (value: string | null) => {
  const n = Number(value);
  return Number.isInteger(n) && n >= 1 ? n : undefined;
};

/**
 * Course notes, page by page. Opens a unit's pages (?unit=), or a document (?doc=, optionally only
 * pages ?first= to ?last=), at ?page= of ?doc=. ?mark= is a page of ?doc= that explains an answer, with
 * the lines to mark in ?quote= and the way back in ?back= (see lib/queries sourceHref).
 */
export default function ReaderPage({ params }: { params: Promise<{ code: string }> }) {
  const { code } = use(params);
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const router = useRouter();
  const searchParams = useSearchParams();
  // What to open is read once: the URL then follows the reading.
  const [target] = useState(() => ({
    unit: searchParams.get('unit'),
    exam: searchParams.get('exam'),
    doc: searchParams.get('doc'),
    page: pageParam(searchParams.get('page')),
    first: pageParam(searchParams.get('first')) ?? 1,
    last: pageParam(searchParams.get('last')),
    mark: pageParam(searchParams.get('mark')),
    quote: searchParams.get('quote'),
    // Only to a page of ours, whatever the link says.
    back: searchParams.get('back')?.match(/^\/student\/.*/)?.[0],
  }));

  const course = useQuery({ queryKey: ['course', code], queryFn: () => coursesApi.get(code), staleTime: 60_000 });
  const unit = useQuery({
    queryKey: ['unit', code, target.unit],
    queryFn: () => readerApi.getUnit(code, target.unit!),
    staleTime: 60_000,
    enabled: !!target.unit,
  });
  const failed = [course, unit].find(q => q.isError && !q.data);

  const parts = useMemo<Part[] | undefined>(() => {
    if (target.unit) return unit.data?.pages;
    if (!course.data) return undefined;
    const readable = (course.data.documents ?? []).filter(d => d.file_url);
    const doc = target.doc ? readable.find(d => d.name === target.doc) : readable[0];
    return doc ? [{ document: doc.name, file_url: doc.file_url!, first: target.first, last: target.last }] : [];
  }, [target, unit.data, course.data]);
  const { pages, size, error, retry } = usePdfPages(parts);

  const start = useMemo(() => {
    const at = (pages ?? []).findIndex(p => p.number === target.page && (!target.doc || p.document === target.doc));
    return Math.max(0, at);
  }, [pages, target]);
  const [index, setIndex] = useState<number | null>(null);
  const [zoom, setZoom] = useState(1);
  const [scan, setScan] = useState(false);
  const [found, setFound] = useState<boolean | null>(null);
  const markAt = useMemo(() => (target.mark && pages ? pages.findIndex(p => p.number === target.mark && p.document === target.doc) : -1), [pages, target]);
  const quote = useMemo(() => (markAt >= 0 && target.quote ? { index: markAt, text: target.quote } : undefined), [markAt, target]);
  const pagesRef = useRef<PagesHandle>(null);
  const current = pages?.[index ?? start];

  // Changing the URL while Next is loading another page would cancel that: someone who scrolls and then
  // clicks "Go back" would stay here.
  const leaving = useRef(false);
  useEffect(() => {
    const onClick = (e: MouseEvent) => {
      const link = (e.target as Element).closest?.<HTMLAnchorElement>('a[href]');
      if (link && e.defaultPrevented && link.pathname !== window.location.pathname) leaving.current = true;
    };
    document.addEventListener('click', onClick);
    return () => document.removeEventListener('click', onClick);
  }, []);

  // A reload, or a link copied from the address bar, comes back to this page.
  useEffect(() => {
    if (!current) return;
    const timer = setTimeout(() => {
      if (!leaving.current) setUrlParams({ doc: current.document, page: String(current.number) });
    }, 300);
    return () => clearTimeout(timer);
  }, [current]);

  // A unit is read as a step of the roadmap; a document is opened from the course.
  const back = target.back ? { href: target.back, label: 'Go back' } : target.unit
    ? { href: roadmapHref(code, target.exam, target.unit), label: 'Back to the roadmap' }
    : { href: courseHref(code), label: 'Back to the course' };
  const doneReading = useMutation({
    mutationFn: () => roadmapApi.doneReading(code, target.unit!),
    onSuccess: roadmap => {
      queryClient.setQueryData(roadmapQuery(code).queryKey, roadmap);
      void queryClient.invalidateQueries({ queryKey: ['unit', code, target.unit] });
      void refreshRewards(queryClient);
      showToast('Reading done. The flashcards are open.', 'success');
      leaving.current = true;
      router.push(back.href);
    },
    onError: err => showToast(getErrorMessage(err, 'Couldn’t save that you’re done reading'), 'error'),
  });

  // ── Tutor ──
  const [chatOpen, setChatOpen] = useState(false);
  const [chatUsed, setChatUsed] = useState(false); // stays loaded once opened, so an answer goes on while it's closed
  const [passage, setPassage] = useState<Passage | null>(null);
  const [narrow, setNarrow] = useState(false);
  const chatButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const query = window.matchMedia(NARROW);
    const update = () => setNarrow(query.matches);
    update();
    query.addEventListener('change', update);
    return () => query.removeEventListener('change', update);
  }, []);
  const covered = chatOpen && narrow;

  const openChat = useCallback(() => {
    setChatUsed(true);
    setChatOpen(true);
  }, []);
  const closeChat = useCallback(() => {
    setChatOpen(false);
    // After the pages can take focus again.
    setTimeout(() => chatButton.current?.focus(), 0);
  }, []);
  const clearPassage = useCallback(() => setPassage(null), []);

  /** A page cited by the tutor is shown here when it is part of what's open. */
  const showSource = useCallback((path: string, page?: number) => {
    const at = pages?.findIndex(p => p.file_url === path && p.number === Number(page ?? p.number)) ?? -1;
    if (at < 0) return false;
    if (window.matchMedia(NARROW).matches) setChatOpen(false);
    pagesRef.current?.goTo(at);
    return true;
  }, [pages]);

  // ── Highlights ──
  const highlightsKey = useMemo(() => ['highlights', code], [code]);
  const highlights = useQuery({ queryKey: highlightsKey, queryFn: () => readerApi.listHighlights(code), staleTime: 60_000 });
  const setHighlights = (change: (list: Highlight[]) => Highlight[]) =>
    queryClient.setQueryData<Highlight[]>(highlightsKey, list => change(list ?? []));
  const save = useMutation({
    mutationFn: (marked: Marked) => readerApi.saveHighlight(code, marked),
    onSuccess: saved => setHighlights(list => [...list.filter(h => h.id !== saved.id), saved]),
    onError: err => showToast(getErrorMessage(err, 'Couldn’t save the highlight'), 'error'),
  });
  const remove = useMutation({
    mutationFn: (highlight: Highlight) => readerApi.deleteHighlight(highlight.id),
    onSuccess: (_, highlight) => setHighlights(list => list.filter(h => h.id !== highlight.id)),
    onError: err => showToast(getErrorMessage(err, 'Couldn’t delete the highlight'), 'error'),
  });
  const saveNew = (marked: Marked) => {
    const known = highlights.data?.some(h => h.document === marked.document && h.page === marked.page && h.text === marked.text);
    if (!known) save.mutate(marked);
  };
  const askAbout = (marked: Marked) => {
    saveNew(marked);
    setPassage({ text: marked.text, document: marked.document, page: marked.page });
    openChat();
  };

  const title = unit.data?.title ?? current?.document ?? target.doc ?? 'Course notes';
  usePageTitle(title);
  useEffect(() => { if (course.data) rememberCourse(code); }, [course.data, code]);
  useStudyTime(pages?.length ? code : null, covered ? 'chat' : 'reading');

  const zoomBy = (step: number) => setZoom(z => ZOOMS[Math.min(ZOOMS.length - 1, Math.max(0, ZOOMS.indexOf(z) + step))]);
  const goTo = (to: number) => pagesRef.current?.goTo(to);
  const at = index ?? start;

  // What to look at on the page that explains an answer, said as it is.
  const [scanned, setScanned] = useState(false);
  if (scan && at === markAt && !scanned) setScanned(true);
  const markText = !target.mark || !pages?.length ? null
    : markAt < 0 ? `Page ${target.mark} isn’t in these notes any more, so they open at the start.`
      : scanned ? 'This page is a scan, so we can’t mark the lines. The answer comes from this page.'
        : !target.quote ? 'The answer comes from this page.'
          : found === null ? null
            : found ? 'The marked lines explain this answer.'
              : 'We couldn’t find the exact lines, but the answer comes from this page.';

  let body: React.ReactNode;
  if (failed) {
    body = <div className={styles.message}><Notice onRetry={() => void failed.refetch()}>{getErrorMessage(failed.error, 'Couldn’t open these notes.')}</Notice></div>;
  } else if (error) {
    body = <div className={styles.message}><Notice onRetry={retry}>{error}</Notice></div>;
  } else if (parts?.length === 0 || pages?.length === 0) {
    body = (
      <div className={styles.message}>
        <Empty title="Nothing to read here" action={<ButtonLink href={back.href}>{back.label}</ButtonLink>}>
          {target.unit ? 'This unit’s pages are no longer in the course notes.' : 'This document or page isn’t in the course notes.'}
        </Empty>
      </div>
    );
  } else if (!pages || !size) {
    body = <div className={styles.message}><Loading label="Loading the pages" lines={8} /></div>;
  } else {
    body = (
      <PdfPages
        ref={pagesRef}
        pages={pages}
        firstSize={size}
        start={start}
        zoom={zoom}
        highlights={highlights.data ?? []}
        onCurrent={setIndex}
        onScan={setScan}
        quote={quote}
        onQuote={setFound}
        onAsk={askAbout}
        onSave={saveNew}
        onDelete={remove.mutate}
      />
    );
  }

  return (
    <AppShell role="student" nav="home" fill>
      <div className={`${styles.layout} ${chatOpen ? styles.withChat : ''}`}>
        <section className={styles.reader} aria-label="Reader" inert={covered}>
          <header className={styles.bar}>
            <Link href={back.href} className={styles.iconBtn} aria-label={back.label} title={back.label}>
              <ChevronLeft size={20} aria-hidden="true" />
            </Link>
            <div className={styles.title}>
              <h1>{title}</h1>
              {current && <p>{unit.data ? `${current.document}, page ${current.number}` : course.data?.course_name}</p>}
            </div>
            {!!pages?.length && (
              <div className={styles.tools}>
                <div className={styles.group} role="group" aria-label="Page">
                  <button type="button" className={styles.iconBtn} onClick={() => goTo(at - 1)} disabled={at === 0} aria-label="Previous page"><ChevronUp size={20} aria-hidden="true" /></button>
                  <PageBox key={at} at={at} total={pages.length} onGo={goTo} />
                  <button type="button" className={styles.iconBtn} onClick={() => goTo(at + 1)} disabled={at === pages.length - 1} aria-label="Next page"><ChevronDown size={20} aria-hidden="true" /></button>
                </div>
                <div className={styles.group} role="group" aria-label="Zoom">
                  <button type="button" className={styles.iconBtn} onClick={() => zoomBy(-1)} disabled={zoom === ZOOMS[0]} aria-label="Zoom out"><Minus size={18} aria-hidden="true" /></button>
                  <button type="button" className={styles.zoom} onClick={() => setZoom(1)} title="Fit the width" aria-label={`Zoom ${zoom * 100}%. Fit the width`}>{zoom * 100}%</button>
                  <button type="button" className={styles.iconBtn} onClick={() => zoomBy(1)} disabled={zoom === ZOOMS.at(-1)} aria-label="Zoom in"><Plus size={18} aria-hidden="true" /></button>
                </div>
              </div>
            )}
            {unit.data && !unit.data.read && !!pages?.length && (
              <Button size="sm" variant="primary" busy={doneReading.isPending} disabled={doneReading.isPending} onClick={() => doneReading.mutate()}>Done reading</Button>
            )}
            <button ref={chatButton} type="button" className={`${styles.iconBtn} ${styles.chatBtn}`} onClick={chatOpen ? closeChat : openChat}
              aria-expanded={chatOpen} aria-controls="reader-chat" aria-label="Tutor" title={chatOpen ? 'Close the tutor' : 'Ask the tutor'}>
              <MessageCircle size={20} aria-hidden="true" />
            </button>
          </header>
          {highlights.isError && !highlights.data && (
            <Notice className={styles.strip} onRetry={() => void highlights.refetch()} retrying={highlights.isFetching}>Couldn’t load your highlights.</Notice>
          )}
          {/* Always there, so that a screen reader announces what appears in it. */}
          <div className={markText ? styles.source : undefined}>
            <p role="status">{markText && at !== markAt && markAt >= 0 ? `The answer is on page ${target.mark}.` : markText}{markText && found && <span className="sr-only"> “{target.quote}”</span>}</p>
            {markText && at !== markAt && markAt >= 0 && <Button size="sm" variant="quiet" onClick={() => goTo(markAt)}>Show it</Button>}
            {markText && target.back && <ButtonLink size="sm" href={target.back}>Go back</ButtonLink>}
          </div>
          <div className={styles.body}>
            {body}
            {scan && !(scanned && at === markAt) && !!pages?.length && (
              <div className={styles.scan} role="status">
                <p>This page is a scan, so its text can’t be selected. Type your question instead.</p>
                {!chatOpen && <Button size="sm" onClick={openChat}>Ask the tutor</Button>}
              </div>
            )}
          </div>
        </section>
        {chatUsed && (
          <SideChat code={code} open={chatOpen} passage={passage} onClearPassage={clearPassage} showSource={showSource} onClose={closeChat} />
        )}
      </div>
    </AppShell>
  );
}

/** "3 of 12", where the 3 can be typed over. Give it `key={at}`, so it follows the scrolling. */
function PageBox({ at, total, onGo }: { at: number; total: number; onGo: (index: number) => void }) {
  const [text, setText] = useState(String(at + 1));
  const go = () => {
    if (text === String(at + 1)) return;
    const n = Math.round(Number(text));
    if (n >= 1 && n <= total) onGo(n - 1);
    else setText(String(at + 1));
  };
  return (
    <form className={styles.pageBox} onSubmit={e => { e.preventDefault(); go(); }}>
      <input type="text" inputMode="numeric" aria-label={`Page, of ${total}`} value={text} onChange={e => setText(e.target.value)} onFocus={e => e.target.select()} onBlur={go} />
      <span aria-hidden="true">of {total}</span>
    </form>
  );
}
