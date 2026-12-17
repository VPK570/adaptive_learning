import { api } from './client';
import { useAuthStore } from '@/lib/store/authStore';
import type { ChatMessage, ChatSession, QueryRequest, ChatFeedbackRequest } from './types';

function parseUserMessage(msg: ChatMessage): { text: string; images: string[] } {
  if (msg.role !== 'user' || !msg.content) return { text: msg.text || msg.content || '', images: [] };
  try {
    const parsed = JSON.parse(msg.content);
    if (parsed && typeof parsed.text === 'string') return parsed;
  } catch {}
  return { text: msg.content, images: [] };
}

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
      onDone: (messageId?: string) => void;
      onCancel: () => void;
      onError: (err: Error) => void;
    },
  ): { close: () => void; cancel: () => void; regenerate: () => void } => {
    const token = useAuthStore.getState().token;
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const url = `${proto}//${window.location.host}/query/ws`;
    let ws = new WebSocket(url);
    let authenticated = false;
    let closed = false;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;

    const send = (msg: object) => {
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify(msg));
      }
    };

    const cleanup = () => {
      closed = true;
      if (reconnectTimer) { clearTimeout(reconnectTimer); reconnectTimer = null; }
      if (ws) { ws.onopen = null; ws.onmessage = null; ws.onerror = null; ws.onclose = null; ws.close(); ws = null; }
    };

    ws.onopen = () => {
      if (!token) {
        cleanup();
        callbacks.onError(new Error('Not authenticated'));
        return;
      }
      send({ type: 'auth', token });
    };

    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === 'auth_ok') {
          authenticated = true;
          send({ type: 'query', data: params });
        } else if (msg.type === 'thinking') { callbacks.onThinking(msg.content); }
        else if (msg.type === 'content') { callbacks.onContent(msg.content); }
        else if (msg.type === 'replace') { callbacks.onReplace?.(msg.content); }
        else if (msg.type === 'metadata') { callbacks.onMetadata(msg); }
        else if (msg.type === 'done') { callbacks.onDone(msg.message_id); }
        else if (msg.type === 'error') { cleanup(); callbacks.onError(new Error(msg.content)); }
      } catch {}
    };

    ws.onerror = () => {
      if (!closed) { cleanup(); callbacks.onError(new Error('WebSocket connection error')); }
    };

    ws.onclose = () => {
      if (!closed) { cleanup(); callbacks.onError(new Error('WebSocket connection closed')); }
    };

    return {
      close: cleanup,
      cancel: () => { send({ type: 'cancel' }); callbacks.onCancel(); },
      regenerate: () => { if (authenticated) send({ type: 'regenerate' }); },
    };
  },
};
