"use client";

import React, { createContext, useContext, useRef } from 'react';
import dynamic from 'next/dynamic';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import rehypeKatex from 'rehype-katex';
import 'katex/dist/katex.min.css';
import CopyButton from './CopyButton';
import { dropOpenCitation, normalizeMath, remarkCitations, remarkMathPunctuation } from '@/lib/markdownText';
import styles from './Markdown.module.css';

const ReactMarkdown = dynamic(() => import('react-markdown'), { ssr: false });

/** Returns an action that opens the cited document, or null when it has no file to open. */
export type CitationOpener = (title: string, page?: number) => (() => void) | null;

const CitationContext = createContext<CitationOpener>(() => null);

function CodeBlock({ children }: { children?: React.ReactNode }) {
  const ref = useRef<HTMLPreElement>(null);
  return (
    <div className={styles.codeBlock}>
      <pre ref={ref} tabIndex={0} aria-label="Code">{children}</pre>
      <CopyButton className={styles.codeCopy} getText={() => ref.current?.textContent?.replace(/\n$/, '') ?? ''} />
    </div>
  );
}

function Cite({ children, ...props }: { children?: React.ReactNode; 'data-title'?: string; 'data-page'?: string }) {
  const opener = useContext(CitationContext);
  const title = props['data-title'] ?? '';
  const open = title ? opener(title, props['data-page'] ? Number(props['data-page']) : undefined) : null;
  return open
    ? <button type="button" className={styles.citation} onClick={open} title={`Open ${title}`}>{children}</button>
    : <span className={styles.citation}>{children}</span>;
}

const COMPONENTS = {
  a: ({ href, title, children }: React.AnchorHTMLAttributes<HTMLAnchorElement>) => (
    <a href={href} title={title} target="_blank" rel="noopener noreferrer">{children}</a>
  ),
  // Answers never carry real images; loading one the model made up would call an outside server.
  img: ({ alt }: React.ImgHTMLAttributes<HTMLImageElement>) => <span>{alt}</span>,
  pre: CodeBlock,
  cite: Cite,
} as React.ComponentProps<typeof ReactMarkdown>['components'];

const INLINE_REMARK = [remarkMath, remarkMathPunctuation];
const REMARK_PLUGINS = [remarkGfm, remarkMath, remarkMathPunctuation, remarkCitations];
// strict:'ignore' keeps KaTeX quiet about e.g. unicode in maths; bad TeX renders as an inline error.
const REHYPE_PLUGINS: React.ComponentProps<typeof ReactMarkdown>['rehypePlugins'] = [[rehypeKatex, { strict: 'ignore' }]];

const noOpener: CitationOpener = () => null;

// No blocks and nothing clickable: this goes inside headings, buttons and flashcards.
const INLINE_COMPONENTS = {
  p: ({ children }: { children?: React.ReactNode }) => <span className={styles.line}>{children}</span>,
  a: ({ children }: { children?: React.ReactNode }) => <>{children}</>,
  img: ({ alt }: React.ImgHTMLAttributes<HTMLImageElement>) => <span>{alt}</span>,
  pre: ({ children }: { children?: React.ReactNode }) => <span className={styles.inlinePre}>{children}</span>,
} as React.ComponentProps<typeof ReactMarkdown>['components'];

const HAS_MARKUP = /[$`*_\\]/;

/** One short piece of study text (a question, an option, a card) with its maths and code rendered. */
export function StudyText({ text }: { text: string }) {
  if (!HAS_MARKUP.test(text)) return <>{text}</>;
  return (
    <span className={styles.inline}>
      <ReactMarkdown remarkPlugins={INLINE_REMARK} rehypePlugins={REHYPE_PLUGINS} components={INLINE_COMPONENTS}>
        {normalizeMath(text)}
      </ReactMarkdown>
    </span>
  );
}

/** Markdown + LaTeX + code + citations of a tutor's answer. */
export default function Markdown({ text, isStreaming = false, openCitation = noOpener }: {
  text: string;
  isStreaming?: boolean;
  openCitation?: CitationOpener;
}) {
  return (
    <CitationContext.Provider value={openCitation}>
      <div className={styles.prose}>
        <ReactMarkdown remarkPlugins={REMARK_PLUGINS} rehypePlugins={REHYPE_PLUGINS} components={COMPONENTS}>
          {normalizeMath(isStreaming ? dropOpenCitation(text) : text)}
        </ReactMarkdown>
      </div>
    </CitationContext.Provider>
  );
}
