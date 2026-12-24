"use client";

import React, { useLayoutEffect, useRef, useState } from 'react';
import { ImageIcon, Quote, RefreshCw, ArrowUp, Square, X } from 'lucide-react';
import type { Passage } from '@/lib/api/types';
import { BLOOM_LEVELS, MAX_QUESTION_LENGTH } from '@/lib/study';
import { useOnline } from '@/lib/useOnline';
import { useCountdown } from './useCountdown';
import { MAX_IMAGES, useImageAttachments } from './useImageAttachments';
import styles from './CourseDetail.module.css';

const MAX_INPUT_LINES = 6;
const SHOW_COUNT_FROM = 800;
/** What a passage sent without a question asks. */
const PASSAGE_QUESTION = 'Explain this part of my notes.';

/** Question box with the Bloom level, search scope and image attachments. */
export default function Composer({
  code, sessionId, inputRef, firstDraft = '', disabled, loading, streaming, limitedUntil,
  bloomLevel, onBloomChange, scopeLabel, onClearScope, passage, onClearPassage, onSend, onStop,
}: {
  code: string;
  sessionId: string | null;
  inputRef: React.RefObject<HTMLTextAreaElement | null>;
  /** Text already in the box when the page opens. */
  firstDraft?: string;
  /** The course isn't available yet. */
  disabled: boolean;
  /** A conversation is loading: typing is fine, sending would be lost when it arrives. */
  loading: boolean;
  streaming: boolean;
  limitedUntil: number | null;
  bloomLevel: number | null;
  onBloomChange: (level: number | null) => void;
  scopeLabel: string;
  /** Given while the search is narrowed. */
  onClearScope?: () => void;
  /** Highlighted text the next question is about. */
  passage?: Passage | null;
  onClearPassage?: () => void;
  /** Returns false when the question wasn't accepted, so the draft is kept. */
  onSend: (text: string, imageIds: string[], imageUrls: string[]) => boolean;
  onStop: () => void;
}) {
  const [draft, setDraft] = useState(firstDraft);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const { attachments, uploading, add, remove } = useImageAttachments(code, sessionId);
  const wait = useCountdown(limitedUntil);
  const online = useOnline();

  // Auto-grow up to MAX_INPUT_LINES, then scroll inside.
  useLayoutEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = 'auto';
    const lineHeight = parseFloat(getComputedStyle(el).lineHeight) || 24;
    const max = lineHeight * MAX_INPUT_LINES;
    el.style.height = `${Math.min(el.scrollHeight, max)}px`;
    el.style.overflowY = el.scrollHeight > max ? 'auto' : 'hidden';
  }, [draft, inputRef]);

  const canSend = (!!draft.trim() || !!passage) && !disabled && !loading && !uploading && wait === 0;

  const send = () => {
    if (streaming || !canSend) return;
    const urls = attachments.map(a => a.signedUrl).filter((u): u is string => !!u);
    if (!onSend(draft.trim() ? draft : PASSAGE_QUESTION, attachments.map(a => a.id), urls)) return;
    setDraft('');
    remove(attachments.map(a => a.id));
  };

  const attachDisabled = streaming || uploading || attachments.length >= MAX_IMAGES || !sessionId;

  const handlePaste = (e: React.ClipboardEvent) => {
    const images = Array.from(e.clipboardData.files).filter(f => f.type.startsWith('image/'));
    // Copying from Office apps puts both text and a picture of it on the clipboard: keep the text.
    if (!images.length || attachDisabled || e.clipboardData.types.includes('text/plain')) return;
    e.preventDefault();
    void add(images);
  };

  // One line of help under the box; the most pressing reason sending is held back wins.
  const notice = wait > 0 ? `You’re sending questions quickly. You can ask again in ${wait}s.`
    : !online ? "You’re offline. Reconnect to ask a question."
    : uploading ? 'Uploading image…'
    : attachments.length > 0 && !draft.trim() && !passage ? 'Add a question about your image to send it.'
    : '';

  return (
    <div className={styles.composer}>
      {attachments.length > 0 && (
        <div className={styles.previews}>
          {attachments.map(a => (
            <div key={a.id} className={styles.preview}>
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={a.url} alt={a.name} />
              <button type="button" onClick={() => remove([a.id])} aria-label={`Remove ${a.name}`} title="Remove image">
                <X size={14} aria-hidden="true" />
              </button>
            </div>
          ))}
        </div>
      )}
      {passage && (
        <div className={styles.passage}>
          <Quote size={16} aria-hidden="true" />
          <div>
            <p className={styles.passageText}>{passage.text}</p>
            <p className={styles.hint}>{passage.document}, page {passage.page}</p>
          </div>
          <button type="button" className={styles.iconBtn} onClick={onClearPassage} aria-label="Remove the highlighted text" title="Remove">
            <X size={16} aria-hidden="true" />
          </button>
        </div>
      )}
      <div className={styles.box}>
        <textarea
          ref={inputRef}
          className={styles.input}
          placeholder={passage ? 'Ask about this, or just send it' : 'Ask about your course'}
          aria-label="Ask a question"
          aria-describedby="composer-notice"
          value={draft}
          maxLength={MAX_QUESTION_LENGTH}
          onChange={(e) => setDraft(e.target.value)}
          onPaste={handlePaste}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              send();
            }
          }}
          rows={1}
          disabled={disabled}
        />
        <input
          ref={fileInputRef}
          type="file"
          accept="image/jpeg,image/png"
          multiple
          hidden
          onChange={e => {
            const files = Array.from(e.target.files ?? []);
            e.target.value = '';  // so the same file can be picked again
            void add(files);
          }}
        />
        <div className={styles.bar}>
          <button
            type="button"
            className={styles.iconBtn}
            onClick={() => fileInputRef.current?.click()}
            disabled={attachDisabled}
            aria-label={uploading ? 'Uploading image' : 'Attach image'}
            title={attachments.length >= MAX_IMAGES ? `Up to ${MAX_IMAGES} images per question` : 'Attach image (JPEG or PNG, up to 5 MB)'}
          >
            {uploading
              ? <RefreshCw size={19} className={styles.spin} aria-hidden="true" />
              : <ImageIcon size={19} aria-hidden="true" />}
          </button>
          <select
            className={styles.level}
            aria-label="Bloom level of the answer"
            title="How demanding the answer should be"
            value={bloomLevel ?? ''}
            onChange={e => onBloomChange(e.target.value ? Number(e.target.value) : null)}
          >
            <option value="">Any level</option>
            {BLOOM_LEVELS.map(b => <option key={b.value} value={b.value}>{b.label}</option>)}
          </select>
          <button
            type="button"
            className={styles.send}
            onClick={streaming ? onStop : send}
            disabled={!streaming && !canSend}
            aria-label={streaming ? 'Stop generating' : 'Send message'}
            title={streaming ? 'Stop (Esc)' : 'Send (Enter)'}
          >
            {streaming ? <Square size={16} fill="currentColor" aria-hidden="true" /> : <ArrowUp size={21} aria-hidden="true" />}
          </button>
        </div>
      </div>
      <p id="composer-notice" className={styles.notice}>
        {notice
          ? <span className={styles.noticeText}>{notice}</span>
          : <span>Answers come from {scopeLabel}. The tutor can be wrong, so check the page it cites.</span>}
        {onClearScope && !notice && <button type="button" onClick={onClearScope}>Use all notes</button>}
        {draft.length >= SHOW_COUNT_FROM && <span>{draft.length}/{MAX_QUESTION_LENGTH}</span>}
      </p>
    </div>
  );
}
