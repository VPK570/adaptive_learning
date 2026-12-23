"use client";

import React, { useCallback, useRef, useState } from 'react';
import { AlertTriangle, ChevronDown, FileText, RefreshCw, ThumbsDown, ThumbsUp } from 'lucide-react';
import CopyButton from '@/app/components/CopyButton';
import Markdown, { type CitationOpener } from '@/app/components/Markdown';
import { Button } from '@/app/components/ui';
import { chatApi } from '@/lib/api/chat';
import { useCountdown } from './useCountdown';
import type { Msg } from './chatTypes';
import styles from './CourseDetail.module.css';

const CHIP_SUGGESTIONS = ['Explain it more simply', 'Give me an example', 'Quiz me on this'];

function MessageImage({ url }: { url: string }) {
  const [src, setSrc] = useState(url);
  const [failed, setFailed] = useState(false);
  const refreshed = useRef(false);
  // Signed URLs are short-lived, so one may have expired while the chat was open: ask for a new one, once.
  const onError = async () => {
    if (refreshed.current) { setFailed(true); return; }
    refreshed.current = true;
    const fresh = await chatApi.refreshImageUrl(url).catch(() => null);
    if (fresh) setSrc(fresh);
    else setFailed(true);
  };
  if (failed) return <span className={styles.hint}>Couldn’t load this image.</span>;
  // eslint-disable-next-line @next/next/no-img-element
  return <img src={src} alt="Uploaded" onLoad={() => { refreshed.current = false; }} onError={() => void onError()} />;
}

function RetryButton({ label, until, onRetry }: { label: string; until: number | null; onRetry: () => void }) {
  const wait = useCountdown(until);
  return (
    <Button size="sm" onClick={onRetry} disabled={wait > 0}>{wait > 0 ? `${label} in ${wait}s` : label}</Button>
  );
}

function ChatMessage({
  msg, feedbackLoading, isStreaming = false, limitedUntil = null, findDocument, onFeedback, onOpenSource, onRegenerate, onChip,
}: {
  msg: Msg;
  feedbackLoading: boolean;
  isStreaming?: boolean;
  /** Epoch ms until which the server refuses new questions. */
  limitedUntil?: number | null;
  /** File path of a course document by title, for citations in saved answers whose sources weren't recorded. */
  findDocument: (title: string) => string | undefined;
  onFeedback: (msgId: string | number, helpful: boolean) => void;
  onOpenSource: (path: string, page?: number) => void;
  /** Only given for the last answer. */
  onRegenerate?: () => void;
  onChip?: (text: string) => void;
}) {
  const text = msg.text || '';
  const { sources } = msg;
  const done = msg.role === 'assistant' && !isStreaming;

  const openCitation = useCallback<CitationOpener>((title, page) => {
    const wanted = title.toLowerCase();
    const path = sources?.find(s => (s.file || s.source_title || '').toLowerCase() === wanted)?.file_url ?? findDocument(title);
    return path ? () => onOpenSource(path, page) : null;
  }, [sources, findDocument, onOpenSource]);

  return (
    <div className={msg.role === 'user' ? styles.question : styles.answer}>
      <span className="sr-only">{msg.role === 'user' ? 'You:' : 'Tutor:'}</span>
      <>
        {msg.images && msg.images.length > 0 && (
          <div className={styles.images}>
            {msg.images.map(url => <MessageImage key={url} url={url} />)}
          </div>
        )}
        {msg.role === 'assistant' && msg.thinkingText && (
          <details className={styles.reasoning}>
            <summary>
              <ChevronDown size={18} aria-hidden="true" />
              How the tutor got here
            </summary>
            <div>{msg.thinkingText}</div>
          </details>
        )}
        {isStreaming && !text ? (
          <div className={styles.thinking} role="img" aria-label="Generating answer" />
        ) : text ? (
          <Markdown text={text} isStreaming={isStreaming} openCitation={openCitation} />
        ) : null}
        {sources && sources.length > 0 && (
          <div className={styles.sources}>
            <span>From</span>
            {sources.map((s, i) => {
              const label = <><FileText size={15} aria-hidden="true" />{s.file || s.source_title}{s.page ? `, page ${s.page}` : ''}</>;
              return s.file_url ? (
                <button key={i} type="button" className={styles.sourceChip} onClick={() => onOpenSource(s.file_url!, s.page)}>{label}</button>
              ) : (
                <span key={i} className={styles.sourceChip}>{label}</span>
              );
            })}
          </div>
        )}
        {msg.redacted && (
          <div className={styles.caution} role="status">
            <span>Parts of this answer were held back so you can work them out yourself. Ask for a hint if you get stuck.</span>
          </div>
        )}
        {msg.verified === false && (
          <div className={styles.caution} role="status">
            <AlertTriangle size={18} aria-hidden="true" />
            <span>This answer may not be based on your course materials. {msg.verificationReason}</span>
          </div>
        )}
        {done && msg.error && (
          <div className={styles.failed} role="alert">
            <AlertTriangle size={18} aria-hidden="true" />
            <span>{msg.error}</span>
            {onRegenerate && (
              <RetryButton
                label={msg.errorCode === 'replaced' ? 'Continue here' : 'Try again'}
                until={limitedUntil}
                onRetry={onRegenerate}
              />
            )}
          </div>
        )}
        {done && !msg.error && (text || msg.stopped) && (
          <div className={styles.actions}>
            {msg.stopped && <span className={styles.hint}>{text ? 'Stopped' : 'Stopped before an answer'}</span>}
            {onRegenerate && (
              <button type="button" className={styles.action} onClick={onRegenerate}>
                <RefreshCw size={16} aria-hidden="true" /> {text ? 'Try another answer' : 'Ask again'}
              </button>
            )}
            {text && <CopyButton className={styles.action} getText={() => text} />}
            {msg.saved && (
              <>
                <button type="button" className={`${styles.action} ${msg.helpful === true ? styles.actionOn : ''}`} onClick={() => onFeedback(msg.id, true)} disabled={feedbackLoading} aria-pressed={msg.helpful === true} title="Helpful">
                  <ThumbsUp size={16} aria-hidden="true" /><span className="sr-only">Helpful</span>
                </button>
                <button type="button" className={`${styles.action} ${msg.helpful === false ? styles.actionOn : ''}`} onClick={() => onFeedback(msg.id, false)} disabled={feedbackLoading} aria-pressed={msg.helpful === false} title="Not helpful">
                  <ThumbsDown size={16} aria-hidden="true" /><span className="sr-only">Not helpful</span>
                </button>
              </>
            )}
          </div>
        )}
        {done && text && !msg.error && !msg.stopped && onChip && (
          <div className={styles.chips}>
            {CHIP_SUGGESTIONS.map(c => (
              <button type="button" key={c} onClick={() => onChip(c)}>{c}</button>
            ))}
          </div>
        )}
      </>
    </div>
  );
}

export default React.memo(ChatMessage);
