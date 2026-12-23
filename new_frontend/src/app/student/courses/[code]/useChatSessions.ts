import { useCallback, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { chatApi } from '@/lib/api/chat';
import { coursesApi } from '@/lib/api/courses';
import type { ChatMessage, ChatSession, Course, StudentCourseMap } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { useToast } from '@/app/components/ToastContext';
import { historyMessages } from './chatUtils';
import type { LoadError, Msg } from './chatTypes';

function describeLoadError(err: unknown, code: string): LoadError {
  const status = axios.isAxiosError(err) ? err.response?.status : undefined;
  if (status === 404) return { kind: 'not-found', message: `There is no course with the code "${code}".` };
  if (status === 403) return { kind: 'forbidden', message: "You're not enrolled in this course." };
  return { kind: 'other', message: getErrorMessage(err, "Couldn't load this course.") };
}

/**
 * The course, its conversations and the messages of the open one.
 * `busyRef` is true while an answer is being streamed: conversations can't be switched then.
 */
export function useChatSessions(code: string, busyRef: React.RefObject<boolean>) {
  const { showToast } = useToast();
  const [course, setCourse] = useState<Course | null>(null);
  const [studentMap, setStudentMap] = useState<StudentCourseMap | null>(null);
  const [loadError, setLoadError] = useState<LoadError | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [loading, setLoading] = useState(true);
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  // List and history failures are non-fatal: the course still loads and each shows an inline retry.
  const [sessionsError, setSessionsError] = useState(false);
  const [historyError, setHistoryError] = useState(false);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Msg[]>([]);
  const [deleting, setDeleting] = useState(false);
  /** Bumped by every conversation switch, so a slower, older request can't overwrite it. */
  const requestRef = useRef(0);
  /** Bumped by every optimistic session-list update, so an older list fetch can't overwrite it. */
  const sessionsVersionRef = useRef(0);

  useEffect(() => {
    if (!code) return;
    const controller = new AbortController();
    Promise.all([
      coursesApi.get(code),
      chatApi.listSessions(code).catch(() => null),
      coursesApi.getStudentMap(code).catch(() => null),
    ])
      .then(async ([courseData, courseSessions, map]) => {
        if (controller.signal.aborted) return;
        const sessionId = courseSessions?.[0]?.session_id ?? (await chatApi.createSession(code)).session_id;
        if (controller.signal.aborted) return;
        let history: ChatMessage[] | null = null;
        try {
          history = await chatApi.getHistory(code, sessionId);
        } catch {
          history = null;
        }
        if (controller.signal.aborted) return;
        setCourse(courseData);
        setStudentMap(map);
        setSessions(courseSessions ?? []);
        setSessionsError(courseSessions === null);
        setActiveSessionId(sessionId);
        setHistoryError(history === null);
        setMessages(history ? historyMessages(history) : []);
      })
      .catch((err) => {
        if (!controller.signal.aborted) setLoadError(describeLoadError(err, code));
      })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [code, reloadKey]);

  const reload = useCallback(() => {
    setLoadError(null);
    setLoading(true);
    setReloadKey(k => k + 1);
  }, []);

  const refreshSessions = useCallback(async () => {
    const version = sessionsVersionRef.current;
    try {
      const next = await chatApi.listSessions(code);
      if (version !== sessionsVersionRef.current) return;
      setSessions(next);
      setSessionsError(false);
    } catch { /* the list on screen stays; it is refreshed after the next answer */ }
  }, [code]);

  /** Optimistically count `delta` messages in a conversation (and title a new one from its first
   * question, as the server does); the next refreshSessions() reconciles with the server. */
  const bumpSession = useCallback((sessionId: string, delta: number, question?: string) => {
    sessionsVersionRef.current++;
    const now = new Date().toISOString();
    setSessions(prev => {
      const existing = prev.find(s => s.session_id === sessionId);
      const count = Math.max(0, (existing?.message_count ?? 0) + delta);
      const title = existing && existing.title !== 'New chat' ? existing.title : (question?.slice(0, 80) || 'New chat');
      const entry: ChatSession = {
        ...(existing ?? { session_id: sessionId, created_at: now }),
        title, message_count: count, updated_at: now,
      };
      return [entry, ...prev.filter(s => s.session_id !== sessionId)];
    });
  }, []);

  const openSession = useCallback(async (sessionId: string) => {
    if (busyRef.current) return;
    const requestId = ++requestRef.current;
    setActiveSessionId(sessionId);
    setLoading(true);
    let next: Msg[] = [];
    let failed = false;
    try {
      next = historyMessages(await chatApi.getHistory(code, sessionId));
    } catch {
      failed = true;
    }
    if (requestId !== requestRef.current) return;
    setHistoryError(failed);
    setMessages(next);
    setLoading(false);
  }, [code, busyRef]);

  const startSession = useCallback(async () => {
    const requestId = requestRef.current;
    const created = await chatApi.createSession(code);
    // Another conversation was opened, or a question asked, while this one was being created.
    if (requestId !== requestRef.current || busyRef.current) return;
    requestRef.current++;  // drop a history request still in flight; this conversation replaces it
    setActiveSessionId(created.session_id);
    setMessages([]);
    setHistoryError(false);
    setLoading(false);
  }, [code, busyRef]);

  const newSession = useCallback(async () => {
    if (busyRef.current) return;
    try {
      await startSession();
    } catch (err) {
      showToast(getErrorMessage(err, 'Failed to start a new chat'), 'error');
    }
  }, [startSession, busyRef, showToast]);

  /** Resolves to true once the conversation is gone. */
  const deleteSession = useCallback(async (sessionId: string): Promise<boolean> => {
    if (busyRef.current) return false;
    setDeleting(true);
    try {
      await chatApi.deleteSession(code, sessionId);
      sessionsVersionRef.current++;
      const remaining = sessions.filter(s => s.session_id !== sessionId);
      setSessions(prev => prev.filter(s => s.session_id !== sessionId));
      if (sessionId === activeSessionId) {
        if (remaining.length > 0) void openSession(remaining[0].session_id);
        else await startSession();
      }
      return true;
    } catch (err) {
      showToast(getErrorMessage(err, 'Failed to delete conversation'), 'error');
      return false;
    } finally {
      setDeleting(false);
    }
  }, [activeSessionId, code, openSession, startSession, sessions, busyRef, showToast]);

  return {
    course, studentMap, loadError, reload, loading,
    sessions, sessionsError, historyError, activeSessionId, deleting,
    messages, setMessages,
    refreshSessions, bumpSession, openSession, newSession, deleteSession,
  };
}
