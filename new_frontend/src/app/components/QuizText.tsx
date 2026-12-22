"use client";

import React from 'react';
import ReactMarkdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import rehypeKatex from 'rehype-katex';
import 'katex/dist/katex.min.css';
import { normalizeMath } from '@/lib/math';
import styles from './QuizText.module.css';

const REMARK_PLUGINS = [remarkGfm, remarkMath];
// strict:'ignore' keeps KaTeX quiet about e.g. unicode in maths; bad TeX renders as an inline error.
const REHYPE_PLUGINS: React.ComponentProps<typeof ReactMarkdown>['rehypePlugins'] = [[rehypeKatex, { strict: 'ignore' }]];

const LINK: Components['a'] = ({ node: _node, ...props }) => <a {...props} target="_blank" rel="noopener noreferrer" />;

// Inside a button or heading only phrasing content is valid, so paragraphs become spans
// and any block structure (lists, headings) is flattened to its text.
const asSpan = ({ node: _node, ...props }: React.HTMLAttributes<HTMLElement> & { node?: unknown }) => <span {...props} />;
const INLINE_COMPONENTS: Components = {
  a: LINK, p: asSpan, h1: asSpan, h2: asSpan, h3: asSpan, h4: asSpan, h5: asSpan, h6: asSpan,
  ul: asSpan, ol: asSpan, li: asSpan, blockquote: asSpan, pre: asSpan,
};
const BLOCK_COMPONENTS: Components = { a: LINK };

/** Markdown and maths ($…$, $$…$$, \(…\), \[…\]) in quiz questions, options and explanations. */
export default function QuizText({ children, inline = false, className }: {
  children: string | null | undefined;
  /** Render inside phrasing-only parents such as buttons and headings. */
  inline?: boolean;
  className?: string;
}) {
  const Tag = inline ? 'span' : 'div';
  return (
    <Tag className={`${styles.text} ${inline ? styles.inline : ''} ${className || ''}`}>
      <ReactMarkdown
        remarkPlugins={REMARK_PLUGINS}
        rehypePlugins={REHYPE_PLUGINS}
        components={inline ? INLINE_COMPONENTS : BLOCK_COMPONENTS}
      >
        {normalizeMath(children || '')}
      </ReactMarkdown>
    </Tag>
  );
}
