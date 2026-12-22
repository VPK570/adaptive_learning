import { api } from './client';
import { useAuthStore } from '@/lib/store/authStore';
import type { ChatMessage, ChatSession, QueryRequest, ChatFeedbackRequest, RewardSummary } from './types';

function parseUserMessage(msg: ChatMessage): { text: string; images: string[] } {
  if (msg.role !== 'user' || !msg.content) return { text: msg.text || msg.content || '', images: [] };
  try {
    const parsed = JSON.parse(msg.content);
    if (parsed && typeof parsed.text === 'string') return parsed;
  } catch {}
  return { text: msg.content, images: [] };
}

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
      /** The server saved the stopped (partial) answer under this id. */
      onStopped?: (messageId: string) => void;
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

    const send = (msg: object) => {
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify(msg));
      }
    };

    const cleanup = () => {
      closed = true;
      if (ws) { ws.onopen = null; ws.onmessage = null; ws.onerror = null; ws.onclose = null; ws.close(); ws = null; }
    };

    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === 'auth_ok') {
          send({ type: 'query', data: params });
        } else if (msg.type === 'thinking') { callbacks.onThinking(msg.content); }
        else if (msg.type === 'content') { callbacks.onContent(msg.content); }
        else if (msg.type === 'replace') { callbacks.onReplace?.(msg.content); }
        else if (msg.type === 'metadata') { callbacks.onMetadata(msg); }
        else if (msg.type === 'done') { callbacks.onDone(msg.message_id, msg.rewards); }
        else if (msg.type === 'stopped') { if (msg.message_id) callbacks.onStopped?.(msg.message_id); }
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
      if (!closed) { cleanup(); callbacks.onError(new Error('Couldn\'t connect to the tutor. Check your connection and try again.')); }
    };

    ws.onclose = (event) => {
      if (closed) return;
      cleanup();
      // Never reconnect on our own here: the other tab would be replaced in turn, forever.
      if (event.code === WS_CLOSE_REPLACED) {
        callbacks.onError(new ChatSocketError('Chat was opened in another tab or window. Send a message to continue here.', 'replaced'));
      } else {
        callbacks.onError(new ChatSocketError('The connection to the tutor was lost. Try again.'));
      }
    };

    return {
      close: cleanup,
      // Stop the server, then drop the socket so no in-flight chunk lands after the stop.
      cancel: () => { send({ type: 'cancel' }); cleanup(); callbacks.onCancel(); },
    };
  },
};
