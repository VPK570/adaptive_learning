"use client";

import React, { useCallback, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useToast } from '@/app/components/ToastContext';
import { chatApi } from '@/lib/api/chat';
import { openAuthenticatedFile } from '@/lib/api/client';
import type { Passage } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { studyPlanQuery, topicsQuery } from '@/lib/queries';
import Composer from './Composer';
import MessageList from './MessageList';
import { narrowing } from './chatUtils';
import { useAnswerStream } from './useAnswerStream';
import { useChatSessions } from './useChatSessions';

const NONE: string[] = [];

/**
 * A course's conversations with the tutor: what the course page and the PDF reader share.
 * `selectedDocs` and `selectedTopics` narrow what answers are looked up in; empty means everything.
 */
export function useCourseChat(code: string, { selectedDocs = NONE, selectedTopics = NONE, showSource }: {
  selectedDocs?: string[];
  selectedTopics?: string[];
  /** Shows a cited page itself and returns true; otherwise the document opens in a new tab. */
  showSource?: (path: string, page?: number) => boolean;
} = {}) {
  const { showToast } = useToast();
  const [bloomLevel, setBloomLevel] = useState<number | null>(null);
  const [feedbackLoading, setFeedbackLoading] = useState<Record<string | number, boolean>>({});
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const busyRef = useRef(false);

  const chat = useChatSessions(code, busyRef);
  const { course, activeSessionId, loading, messages, setMessages, newSession } = chat;
  const { data: structuredTopics = [] } = useQuery({ ...topicsQuery(code), enabled: !!course });
  const { data: plan } = useQuery({ ...studyPlanQuery(code), enabled: !!course });

  const materials = useMemo(() => course?.documents ?? [], [course]);
  const sourceTitles = useMemo(() => narrowing(selectedDocs, materials.length), [selectedDocs, materials]);
  const topics = useMemo(() => narrowing(selectedTopics, structuredTopics.length), [selectedTopics, structuredTopics]);

  const { streaming, limitedUntil, announcement, ask, regenerate, stop } = useAnswerStream({
    code, sessionId: activeSessionId, bloomLevel, sourceTitles, topics, busyRef, messages, setMessages,
    bumpSession: chat.bumpSession, refreshSessions: chat.refreshSessions,
  });

  /** Back to the question box after a button that disappears; not on touch, where it opens the keyboard. */
  const focusInput = useCallback(() => {
    if (window.matchMedia('(pointer: fine)').matches) inputRef.current?.focus();
  }, []);

  const send = useCallback((text: string, imageIds: string[], imageUrls: string[], passage?: Passage) => {
    if (!text.trim() || busyRef.current || loading || !course || !activeSessionId) return false;
    ask(text, imageIds, imageUrls, passage);
    focusInput();
    return true;
  }, [ask, loading, course, activeSessionId, focusInput]);

  const onChip = useCallback((text: string) => { send(text, [], []); }, [send]);

  const onRegenerate = useCallback(() => {
    void regenerate();
    focusInput();
  }, [regenerate, focusInput]);

  const onEdit = useCallback((text: string) => {
    void regenerate(text);
    focusInput();
  }, [regenerate, focusInput]);

  const onOpenSource = useCallback((path: string, page?: number) => {
    if (showSource?.(path, page)) return;
    openAuthenticatedFile(path, page).catch((err) => showToast(getErrorMessage(err, 'Couldn’t open that document'), 'error'));
  }, [showSource, showToast]);

  const findDocument = useCallback(
    (title: string) => materials.find(d => d.name.toLowerCase() === title.toLowerCase())?.file_url,
    [materials],
  );

  const onFeedback = useCallback(async (msgId: string | number, helpful: boolean) => {
    setFeedbackLoading(prev => ({ ...prev, [msgId]: true }));
    try {
      await chatApi.messageFeedback(msgId, helpful);
      setMessages(prev => prev.map(m => m.id === msgId ? { ...m, helpful } : m));
      showToast('Thanks, noted', 'success');
    } catch (err) {
      showToast(getErrorMessage(err, 'Couldn’t save your feedback'), 'error');
    }
    setFeedbackLoading(prev => ({ ...prev, [msgId]: false }));
  }, [setMessages, showToast]);

  const startNew = useCallback(() => {
    void newSession();
    focusInput();
  }, [newSession, focusInput]);

  // First questions to offer: the next steps of the study plan, else the first topics of the syllabus.
  const starters = useMemo(() => {
    const names = [
      ...(plan?.items ?? []).map(item => item.topic),
      ...structuredTopics.map(t => t.topic_name),
    ].filter((n, i, all): n is string => !!n && all.indexOf(n) === i);
    const [a, b, c] = names;
    return [
      a ? `Explain ${a} from the beginning` : 'What are the main ideas in this course?',
      b && `Show me a worked example of ${b}`,
      c && `What do people usually get wrong about ${c}?`,
    ].filter((q): q is string => !!q);
  }, [plan, structuredTopics]);

  return {
    ...chat, code, structuredTopics, materials, sourceTitles, topics, inputRef, focusInput, startNew, send, stop, onOpenSource,
    streaming, limitedUntil, announcement, bloomLevel, setBloomLevel, feedbackLoading, starters,
    findDocument, onFeedback, onRegenerate, onEdit, onChip,
  };
}

/** The open conversation and the question box under it. */
export function ChatPane({ chat, firstDraft, scopeLabel = 'all your course notes', onClearScope, passage, onClearPassage }: {
  chat: ReturnType<typeof useCourseChat>;
  firstDraft?: string;
  scopeLabel?: string;
  onClearScope?: () => void;
  /** Highlighted text the next question is about. */
  passage?: Passage | null;
  onClearPassage?: () => void;
}) {
  const { activeSessionId, loading, streaming, limitedUntil } = chat;
  return (
    <>
      <p className="sr-only" role="status">{chat.announcement}</p>
      <MessageList
        sessionId={activeSessionId}
        messages={chat.messages}
        loading={loading}
        historyError={chat.historyError}
        onRetryHistory={() => { if (activeSessionId) void chat.openSession(activeSessionId); }}
        streaming={streaming}
        limitedUntil={limitedUntil}
        feedbackLoading={chat.feedbackLoading}
        starters={chat.starters}
        findDocument={chat.findDocument}
        onFeedback={chat.onFeedback}
        onOpenSource={chat.onOpenSource}
        onRegenerate={chat.onRegenerate}
        onEdit={chat.onEdit}
        onChip={chat.onChip}
      />
      <Composer
        code={chat.code}
        sessionId={activeSessionId}
        inputRef={chat.inputRef}
        firstDraft={firstDraft}
        disabled={!chat.course}
        loading={loading}
        streaming={streaming}
        limitedUntil={limitedUntil}
        bloomLevel={chat.bloomLevel}
        onBloomChange={chat.setBloomLevel}
        scopeLabel={scopeLabel}
        onClearScope={onClearScope}
        passage={passage}
        onClearPassage={onClearPassage}
        onSend={(text, imageIds, imageUrls) => {
          const sent = chat.send(text, imageIds, imageUrls, passage ?? undefined);
          if (sent) onClearPassage?.();
          return sent;
        }}
        onStop={chat.stop}
      />
    </>
  );
}
