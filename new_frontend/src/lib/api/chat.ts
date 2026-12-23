import { api } from './client';
import { useAuthStore } from '@/lib/store/authStore';
import type { ChatMessage, ChatSession, QueryRequest, ChatFeedbackRequest, RewardSummary } from './types';

/** Chat socket failure. `code` is set for the server's per-user limits, for a failed answer
 * (`generation_failed`, e.g. the model provider is down; nothing was saved, so Retry re-asks) and
 * for a socket that another tab/window of the same user replaced (close code 4000). */
export class ChatSocketError extends Error {
  code?: 'busy' | 'rate_limited' | 'replaced' | 'generation_failed' | 'internal';
  retryAfter?: number;
  constructor(message: string, code?: ChatSocketError['code'], retryAfter?: number) {
    super(message);
    this.name = 'ChatSocketError';
    this.code = code;
    this.retryAfter = retryAfter;
  }
}

/** Server closes an older socket with this code when the same user opens a newer one. */
const WS_CLOSE_REPLACED = 4000;
/** ...and with this one when the session is no longer valid (expired, revoked, account disabled). */
const WS_CLOSE_UNAUTHORIZED = 1008;
/** Give up on a handshake that never completes (e.g. a proxy that swallows the upgrade). */
const HANDSHAKE_TIMEOUT_MS = 15_000;
/** A dropped network doesn't close a socket, so ping; no reply by the next ping means it is gone. */
const PING_INTERVAL_MS = 20_000;
const CONNECTION_LOST = 'The connection to the tutor was lost. Try again.';

export const chatApi = {
  listSessions: (courseCode: string) =>
    api.get<ChatSession[]>('/chat-sessions', { params: { course_code: courseCode } }).then(r => r.data),
  createSession: (courseCode: string) =>
    api.post<{ session_id: string; course_code: string }>('/chat-sessions', null, { params: { course_code: courseCode } }).then(r => r.data),
  deleteSession: (courseCode: string, sessionId: string) =>
    api.delete('/chat-sessions/' + sessionId, { params: { course_code: courseCode } }).then(r => r.data),

  /** Returns the image id (for the query) and a short-lived signed URL (for display). */
  uploadImage: (file: File, courseCode: string, sessionId: string) => {
    const formData = new FormData();
    formData.append('file', file);
    formData.append('session_id', sessionId);
    formData.append('course_code', courseCode);
    return api.post<{ image_id: string; url: string | null }>('/chat-images', formData).then(r => r.data);
  },

  getHistory: (courseCode: string, sessionId: string) =>
    api.get<ChatMessage[]>('/chat-history', { params: { course_code: courseCode, session_id: sessionId } }).then(r => r.data),
  saveMessage: (courseCode: string, sessionId: string, role: string, content: string) =>
    api.post('/chat-history', null, { params: { course_code: courseCode, session_id: sessionId, role, content } }).then(r => r.data),
  clearHistory: (courseCode: string, sessionId: string) =>
    api.delete('/chat-history', { params: { course_code: courseCode, session_id: sessionId } }).then(r => r.data),

  feedback: (data: ChatFeedbackRequest) =>
    api.post<{ status: string; bloom_level?: number }>('/chat/feedback', data).then(r => r.data),
  messageFeedback: (messageId: string | number, helpful: boolean) =>
    api.post('/chat/message/' + encodeURIComponent(String(messageId)) + '/feedback', { helpful }).then(r => r.data),
  /** Deletes a saved assistant answer and the question before it (Regenerate/Retry re-asks it). */
  deleteMessage: (messageId: string | number) =>
    api.delete('/chat/message/' + encodeURIComponent(String(messageId))).then(r => r.data),

  queryWebSocket: (
    params: {
      question: string; course_code: string; session_id: string;
      language?: string; mastery?: number; bloom_level?: number;
      top_k?: number; image_ids?: string[];
      source_titles?: string[]; topics?: string[];
    },
    callbacks: {
      onThinking: (text: string) => void;
      onContent: (text: string) => void;
      /** Output guardrails rewrote an already-streamed answer: replace the whole text. */
      onReplace?: (text: string) => void;
      onMetadata: (meta: Record<string, unknown>) => void;
      onDone: (messageId?: string, rewards?: RewardSummary | null) => void;
      onCancel: () => void;
      onError: (err: Error) => void;
    },
  ): { close: () => void; cancel: () => void } => {
    const token = useAuthStore.getState().token;
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const url = `${proto}//${window.location.host}/query/ws`;
    if (!token) {
      queueMicrotask(() => callbacks.onError(new Error('Not authenticated')));
      return { close: () => {}, cancel: () => {} };
    }
    // The server authenticates the handshake itself (before accepting), so the JWT travels as a
    // subprotocol: browsers cannot set headers on a WebSocket, and a query string would be logged.
    let ws = new WebSocket(url, ['bearer', token]);
    let closed = false;
    let authed = false;
    let awaitingPong = false;
    let pingTimer: ReturnType<typeof setInterval> | undefined;

    // A rejected handshake looks like any network failure to the browser. If it happened before
    // auth_ok, ask the REST API: a 401 there means the session expired (or was revoked by a
    // password change), and the client interceptor sends the user to sign in again.
    const checkSessionIfRejected = (closeCode?: number) => {
      if (!authed || closeCode === WS_CLOSE_UNAUTHORIZED) api.get('/users/me').catch(() => {});
    };

    const send = (msg: object) => {
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify(msg));
      }
    };

    const cleanup = () => {
      closed = true;
      clearTimeout(handshakeTimer);
      clearInterval(pingTimer);
      if (ws) { ws.onopen = null; ws.onmessage = null; ws.onerror = null; ws.onclose = null; ws.close(); ws = null; }
    };

    const fail = (message: string) => {
      if (closed) return;
      cleanup();
      callbacks.onError(new ChatSocketError(message));
    };

    const handshakeTimer = setTimeout(
      () => fail('The tutor is taking too long to respond. Try again.'), HANDSHAKE_TIMEOUT_MS);

    const ping = () => {
      if (awaitingPong) { fail(CONNECTION_LOST); return; }
      awaitingPong = true;
      send({ type: 'ping' });
    };

    ws.onmessage = (event) => {
      awaitingPong = false;
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === 'auth_ok') {
          authed = true;
          clearTimeout(handshakeTimer);
          pingTimer = setInterval(ping, PING_INTERVAL_MS);
          send({ type: 'query', data: params });
        } else if (msg.type === 'thinking') { callbacks.onThinking(msg.content); }
        else if (msg.type === 'content') { callbacks.onContent(msg.content); }
        else if (msg.type === 'replace') { callbacks.onReplace?.(msg.content); }
        else if (msg.type === 'metadata') { callbacks.onMetadata(msg); }
        else if (msg.type === 'done') { callbacks.onDone(msg.message_id, msg.rewards); }
        else if (msg.type === 'error') {
          if (msg.code === 'busy' || msg.code === 'rate_limited') {
            // Limit errors leave the socket open: the running answer (if any) keeps streaming.
            callbacks.onError(new ChatSocketError(msg.content, msg.code, msg.retry_after));
          } else {
            cleanup();
            callbacks.onError(new ChatSocketError(msg.content, msg.code));
          }
        }
      } catch {}
    };

    ws.onerror = () => {
      if (!closed) {
        cleanup();
        checkSessionIfRejected();
        callbacks.onError(new Error('Couldn\'t connect to the tutor. Check your connection and try again.'));
      }
    };

    ws.onclose = (event) => {
      if (closed) return;
      cleanup();
      checkSessionIfRejected(event.code);
      // Never reconnect on our own here: the other tab would be replaced in turn, forever.
      if (event.code === WS_CLOSE_REPLACED) {
        callbacks.onError(new ChatSocketError('Chat was opened in another tab or window. Send a message to continue here.', 'replaced'));
      } else {
        callbacks.onError(new ChatSocketError(CONNECTION_LOST));
      }
    };

    return {
      close: cleanup,
      // Stop the server, then drop the socket so no in-flight chunk lands after the stop.
      cancel: () => { send({ type: 'cancel' }); cleanup(); callbacks.onCancel(); },
    };
  },
};
