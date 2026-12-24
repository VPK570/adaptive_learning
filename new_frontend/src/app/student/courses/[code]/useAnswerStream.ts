import { useCallback, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { useQueryClient } from '@tanstack/react-query';
import { chatApi, ChatSocketError } from '@/lib/api/chat';
import { announceBadges, refreshRewards } from '@/lib/rewards';
import { getErrorMessage } from '@/lib/errors';
import type { Passage } from '@/lib/api/types';
import { useToast } from '@/app/components/ToastContext';
import type { Msg } from './chatTypes';

/** Chunks arrive faster than markdown can usefully re-render, so they are applied in batches. */
const FLUSH_MS = 50;

type Options = {
  code: string;
  sessionId: string | null;
  bloomLevel: number | null;
  /** Empty lists mean "all course materials". */
  sourceTitles: string[];
  topics: string[];
  messages: Msg[];
  setMessages: React.Dispatch<React.SetStateAction<Msg[]>>;
  bumpSession: (sessionId: string, delta: number, question?: string) => void;
  refreshSessions: () => Promise<void>;
  /** Shared with useChatSessions; true from the moment a question is accepted until it ends. */
  busyRef: React.RefObject<boolean>;
};

type Sources = Msg['sources'];

function toSources(meta: Record<string, unknown>): Sources {
  const raw = (meta.cited_sources || meta.sources || []) as Array<Record<string, unknown>>;
  return raw.map(s => ({
    file: (s.source_title || s.file) as string,
    page: s.page as number,
    file_url: s.file_url as string,
  }));
}

/** Asking a question and streaming its answer into the message list; stop, retry and regenerate. */
export function useAnswerStream({
  code, sessionId, bloomLevel, sourceTitles, topics, messages, setMessages, bumpSession, refreshSessions, busyRef,
}: Options) {
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const [streaming, setStreaming] = useState(false);
  /** Epoch ms until which the server refuses new questions (rate limit). */
  const [limitedUntil, setLimitedUntil] = useState<number | null>(null);
  /** Short progress text for screen readers; the streamed text itself is not announced. */
  const [announcement, setAnnouncement] = useState('');
  const socketRef = useRef<{ close: () => void; cancel: () => void } | null>(null);

  useEffect(() => () => {
    socketRef.current?.close();
    busyRef.current = false;
  }, [busyRef]);

  /** Append the question and an empty answer bubble, then stream the answer into it. */
  const ask = useCallback((question: string, imageIds: string[], imageUrls: string[], passage?: Passage) => {
    if (!sessionId) return;
    const answerId = crypto.randomUUID();
    setMessages(prev => [
      ...prev,
      { id: crypto.randomUUID(), role: 'user', text: question, images: [...imageUrls], imageIds: [...imageIds], passage },
      { id: answerId, role: 'assistant', text: '', thinkingText: '' },
    ]);
    bumpSession(sessionId, 1, question);
    setStreaming(true);
    setAnnouncement('Generating answer…');
    busyRef.current = true;

    const update = (fn: (m: Msg) => Msg) =>
      setMessages(prev => prev.map(m => (m.id === answerId ? fn(m) : m)));

    let pending = { text: '', thinking: '' };
    let flushTimer: ReturnType<typeof setTimeout> | undefined;
    const flush = () => {
      clearTimeout(flushTimer);
      flushTimer = undefined;
      const { text, thinking } = pending;
      if (!text && !thinking) return;
      pending = { text: '', thinking: '' };
      update(m => ({ ...m, text: (m.text || '') + text, thinkingText: (m.thinkingText || '') + thinking }));
    };
    const scheduleFlush = () => { flushTimer ??= setTimeout(flush, FLUSH_MS); };

    let finished = false;
    /** Ends this turn once; false when it already ended. */
    const finish = (status: string, keepSocket = false) => {
      if (finished) return false;
      flush();
      finished = true;
      busyRef.current = false;
      setStreaming(false);
      setAnnouncement(status);
      // Limit errors ("busy", "rate_limited") leave the socket open; every question opens its own.
      if (!keepSocket) handle.close();
      return true;
    };

    socketRef.current?.close();
    const handle = chatApi.queryWebSocket(
      {
        question, course_code: code, session_id: sessionId,
        bloom_level: bloomLevel, image_ids: imageIds.length > 0 ? imageIds : undefined,
        source_titles: sourceTitles.length > 0 ? sourceTitles : undefined,
        topics: topics.length > 0 ? topics : undefined,
        passage,
      },
      {
        onThinking: (content) => {
          if (finished) return;
          pending.thinking += content;
          scheduleFlush();
        },
        onContent: (content) => {
          if (finished) return;
          pending.text += content;
          scheduleFlush();
        },
        // Output guardrails rewrote an already-streamed answer.
        onReplace: (content) => {
          if (finished) return;
          pending.text = '';
          update(m => ({ ...m, text: content }));
        },
        onMetadata: (meta) => {
          if (finished) return;
          update(m => ({
            ...m,
            sources: toSources(meta),
            verified: meta.verified as boolean,
            verificationReason: meta.verification_reason as string,
            redacted: meta.redacted as boolean,
          }));
        },
        onDone: (messageId, rewards) => {
          if (!finish('Answer ready.')) return;
          announceBadges(showToast, rewards?.new_badges);
          if (rewards) refreshRewards(queryClient);
          update(m => {
            if (!m.text) return { ...m, error: 'No answer was returned. Please try again.' };
            return messageId ? { ...m, id: messageId, saved: true } : m;
          });
          refreshSessions();
        },
        onCancel: () => {
          if (!finish('Stopped.', true)) return;
          update(m => ({ ...m, stopped: true }));
          refreshSessions();  // stopped before any text: nothing is saved
        },
        // The server kept the partial answer (#165): adopt its id so feedback and Regenerate use it.
        onStopped: (messageId) => {
          update(m => ({ ...m, id: messageId, saved: true }));
          refreshSessions();
        },
        onError: (err) => {
          if (!finish('')) return;  // the error banner announces itself
          const limit = err instanceof ChatSocketError ? err : null;
          let message = getErrorMessage(err, 'Something went wrong while answering.');
          if (limit?.code === 'rate_limited' && limit.retryAfter) {
            setLimitedUntil(Date.now() + limit.retryAfter * 1000);
            message = "You're sending questions too quickly.";  // the button counts down instead
          }
          update(m => ({ ...m, error: message, errorCode: limit?.code }));
          refreshSessions();  // a failed turn is not saved
        },
      },
    );
    socketRef.current = handle;
  }, [code, sessionId, bloomLevel, sourceTitles, topics, setMessages, refreshSessions, bumpSession, busyRef, showToast, queryClient]);

  /** Regenerate / Retry: drop the last question + answer (server copy too) and ask again, with `edited` as the question if given. */
  const regenerate = useCallback(async (edited?: string) => {
    if (busyRef.current || !sessionId) return;
    const lastAssistant = messages[messages.length - 1];
    if (!lastAssistant || lastAssistant.role !== 'assistant') return;
    let userIdx = messages.length - 2;
    while (userIdx >= 0 && messages[userIdx].role !== 'user') userIdx--;
    if (userIdx < 0) return;
    const question = messages[userIdx];

    busyRef.current = true;
    if (lastAssistant.saved) {
      try {
        await chatApi.deleteMessage(lastAssistant.id);
      } catch (err) {
        const status = axios.isAxiosError(err) ? err.response?.status : undefined;
        if (status !== 404) {
          busyRef.current = false;
          showToast(getErrorMessage(err, "Couldn't regenerate this answer"), 'error');
          return;
        }
      }
      bumpSession(sessionId, -2);  // the saved question + answer are gone; ask() re-adds one
    }
    setMessages(prev => prev.slice(0, userIdx));
    ask(edited ?? question.text ?? '', question.imageIds || [], question.images || [], question.passage);
  }, [messages, sessionId, ask, bumpSession, setMessages, busyRef, showToast]);

  const stop = useCallback(() => socketRef.current?.cancel(), []);

  return { streaming, limitedUntil, announcement, ask, regenerate, stop };
}
