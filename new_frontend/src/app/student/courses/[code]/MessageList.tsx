"use client";

import React, { useEffect } from 'react';
import { ArrowDown } from 'lucide-react';
import { Loading, Notice } from '@/app/components/ui';
import ChatMessage from './ChatMessage';
import { useStickToBottom } from './useStickToBottom';
import type { Msg } from './chatTypes';
import styles from './CourseDetail.module.css';

/** The scrolling conversation: loading, failed, empty, or the messages themselves. */
export default function MessageList({
  sessionId, messages, loading, historyError, onRetryHistory, streaming, limitedUntil,
  feedbackLoading, starters, findDocument, onFeedback, onOpenSource, onRegenerate, onEdit, onChip,
}: {
  sessionId: string | null;
  messages: Msg[];
  loading: boolean;
  historyError: boolean;
  onRetryHistory: () => void;
  streaming: boolean;
  limitedUntil: number | null;
  feedbackLoading: Record<string | number, boolean>;
  /** Questions to offer in an empty conversation. */
  starters: string[];
  findDocument: (title: string) => string | undefined;
  onFeedback: (msgId: string | number, helpful: boolean) => void;
  onOpenSource: (path: string, page?: number) => void;
  onRegenerate: () => void;
  onEdit: (text: string) => void;
  onChip: (text: string) => void;
}) {
  const { scrollRef, contentRef, atBottom, onScroll, stick } = useStickToBottom();

  // Opening a conversation or asking a question always goes to the latest message.
  const lastQuestionId = messages.findLast(m => m.role === 'user')?.id;
  useEffect(() => { stick(); }, [sessionId, lastQuestionId, stick]);

  return (
    <div className={styles.scrollArea}>
      <div className={styles.scroller} ref={scrollRef} onScroll={onScroll} tabIndex={0} role="region" aria-label="Conversation">
        <div className={styles.messages} ref={contentRef}>
          {loading ? (
            <Loading label="Loading conversation" lines={5} />
          ) : historyError && messages.length === 0 ? (
            <Notice onRetry={onRetryHistory}>Couldn’t load this conversation.</Notice>
          ) : messages.length === 0 ? (
            <div className={styles.start}>
              <h2>What do you want to understand?</h2>
              <p>Answers come from your course notes, with the page they’re on.</p>
              <ul>
                {starters.map(q => <li key={q}><button type="button" onClick={() => onChip(q)}>{q}</button></li>)}
              </ul>
            </div>
          ) : (
            messages.map((msg, idx) => {
              const isLastQuestion = msg.id === lastQuestionId && messages[messages.length - 1].role === 'assistant';
              const isLastAnswer = idx === messages.length - 1 && msg.role === 'assistant';
              return (
                <ChatMessage
                  key={msg.id}
                  msg={msg}
                  isStreaming={streaming && isLastAnswer}
                  limitedUntil={isLastAnswer ? limitedUntil : null}
                  feedbackLoading={!!feedbackLoading[msg.id]}
                  findDocument={findDocument}
                  onFeedback={onFeedback}
                  onOpenSource={onOpenSource}
                  onRegenerate={isLastAnswer && !streaming ? onRegenerate : undefined}
                  onEdit={isLastQuestion && !streaming ? onEdit : undefined}
                  onChip={isLastAnswer && !streaming ? onChip : undefined}
                />
              );
            })
          )}
        </div>
      </div>
      {!atBottom && !loading && messages.length > 0 && (
        <button type="button" className={styles.jumpBtn} onClick={stick}>
          <ArrowDown size={16} aria-hidden="true" /> Latest message
        </button>
      )}
    </div>
  );
}
