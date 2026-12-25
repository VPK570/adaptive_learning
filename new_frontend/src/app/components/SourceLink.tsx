"use client";

import React, { useEffect, useRef, useState } from 'react';
import { usePathname, useSearchParams } from 'next/navigation';
import { FileText } from 'lucide-react';
import type { NoteSource } from '@/lib/api/types';
import { setUrlParams, sourceHref } from '@/lib/queries';
import { ButtonLink } from './ui';

/** The link a student left the page through. In the URL, so the browser's back button works as well. */
const RETURN_PARAM = 'at';

/** Whether this visit comes back from the notes. A page that focuses its heading leaves that out then. */
export const isReturning = (params: { has: (name: string) => boolean }) => params.has(RETURN_PARAM);

/**
 * "Go to PDF" (#205): opens the notes where an answer is explained, and is in view and focused again after
 * going back. Show it only once the question is answered: the quote can give the answer away. Shows nothing
 * without a source. The page itself must be able to come back from its URL alone.
 */
export default function SourceLink({ course, source, id, about }: {
  course: string;
  source?: NoteSource | null;
  /** Tells the links of a page apart, and is the same when the page is opened again. */
  id: string;
  /** The question, for screen readers. */
  about: string;
}) {
  const pathname = usePathname();
  const params = useSearchParams();
  const link = useRef<HTMLSpanElement>(null);
  const [cameBack] = useState(() => params.get(RETURN_PARAM) === id);
  useEffect(() => {
    if (!cameBack) return;
    link.current?.scrollIntoView({ block: 'center' });
    link.current?.querySelector('a')?.focus({ preventScroll: true });
    setUrlParams({ [RETURN_PARAM]: null });
  }, [cameBack]);
  if (!source) return null;

  const back = new URLSearchParams(params);
  back.set(RETURN_PARAM, id);
  return (
    <span ref={link}>
      <ButtonLink
        size="sm"
        href={sourceHref(course, source, `${pathname}?${back}`)}
        onClick={e => { if (!e.ctrlKey && !e.metaKey && !e.shiftKey) setUrlParams({ [RETURN_PARAM]: id }); }}
      >
        <FileText size={16} aria-hidden="true" />
        <span>Go to PDF, page {source.page}<span className="sr-only"> for: {about}</span></span>
      </ButtonLink>
    </span>
  );
}
