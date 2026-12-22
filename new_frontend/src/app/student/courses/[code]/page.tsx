"use client";

import React, { useState, useRef, useEffect, useCallback, useLayoutEffect, use } from 'react';
import { useRouter } from 'next/navigation';
import Link from 'next/link';
import axios from 'axios';
import { FileText, Send, BookOpen, Sparkles, Copy, ThumbsUp, ThumbsDown, Zap, ChevronDown, ImageIcon, X, Square, RefreshCw, ExternalLink, MessageSquare, Plus, Trash2, Check, AlertTriangle, ListChecks } from 'lucide-react';
import dynamic from 'next/dynamic';
const ReactMarkdown = dynamic(() => import('react-markdown'), { ssr: false });
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import rehypeKatex from 'rehype-katex';
import 'katex/dist/katex.min.css';
import { openAuthenticatedFile } from '@/lib/api/client';
import AppShell from '@/app/components/AppShell';
import ProgressBar from '@/app/components/ProgressBar';
import Modal from '@/app/components/Modal';
import CurriculumView from '@/app/components/CurriculumView';
import { coursesApi } from '@/lib/api/courses';
import { chatApi } from '@/lib/api/chat';
import type { Course, ChatMessage as ApiChatMessage, ChatSession, StudentCourseMap } from '@/lib/api/types';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useToast } from '@/app/components/ToastContext';
import { announceBadges, refreshRewards } from '@/lib/rewards';
import { getErrorMessage } from '@/lib/errors';
import styles from './CourseDetail.module.css';

const BLOOM_LABELS = ['Remember', 'Understand', 'Apply', 'Analyze', 'Evaluate', 'Create'] as const;
const BLOOM_OPTIONS: (number | null)[] = [null, 1, 2, 3, 4, 5, 6];
const MAX_IMAGE_BYTES = 5 * 1024 * 1024;
const MAX_INPUT_LINES = 6;
/** How close (px) to the bottom counts as "following" the conversation. */
const STICK_THRESHOLD = 80;

/** Client-side state carried on top of the API message shape. */
type Msg = ApiChatMessage & {
  /** Uploaded image ids of a question (`images` holds the signed display URLs); reused on Regenerate. */
  imageIds?: string[];
  /** Persisted on the server (has a real id that feedback/regenerate can use). */
  saved?: boolean;
  /** Streaming failed; shown inline with a Retry button. */
  error?: string;
};

type LoadError = { kind: 'not-found' | 'forbidden' | 'other'; message: string };

function cite(text: string) {
  return text.replace(
    /\[(Source|Curriculum):([^\]]*)\]/g,
    (_, type, rest) => `**${type}:${rest}**`
  );
}

function bloomLabel(level: number | null) {
  return level ? `L${level}: ${BLOOM_LABELS[level - 1]}` : 'Auto';
}

const CHIP_SUGGESTIONS = ['Explain further', 'Give a concrete example', 'Quiz me on this'];

const REMARK_PLUGINS = [remarkGfm, remarkMath];
// strict:'ignore' keeps KaTeX quiet about e.g. unicode in maths; bad TeX renders as an inline error.
const REHYPE_PLUGINS: React.ComponentProps<typeof ReactMarkdown>['rehypePlugins'] = [[rehypeKatex, { strict: 'ignore' }]];

/** remark-math understands $…$ and $$…$$; rewrite the \(…\) and \[…\] forms models also emit.
 *  Code spans and fenced blocks are left untouched. */
function normalizeMath(text: string) {
  return text
    .split(/(```[\s\S]*?(?:```|$)|`[^`\n]*`)/g)
    .map((part, i) => (i % 2 === 1 ? part : part
      .replace(/\\\[([\s\S]+?)\\\]/g, (_, m: string) => `\n$$\n${m.trim()}\n$$\n`)
      .replace(/\\\(([\s\S]+?)\\\)/g, (_, m: string) => `$${m.trim()}$`)))
    .join('');
}

const MARKDOWN_COMPONENTS = {
  a: (props: React.AnchorHTMLAttributes<HTMLAnchorElement>) => <a {...props} target="_blank" rel="noopener noreferrer" />,
};

function parseUserContent(content: string): { text: string; images: string[] } {
  try {
    const p = JSON.parse(content);
    if (p && typeof p === 'object' && typeof p.text === 'string') {
      return { text: p.text, images: Array.isArray(p.images) ? p.images : [] };
    }
  } catch {}
  return { text: content, images: [] };
}

function historyMessages(history: ApiChatMessage[]): Msg[] {
  return (Array.isArray(history) ? history : []).map((h, i) => {
    const user = h.role === 'user' ? parseUserContent(h.content || '') : null;
    return {
      id: h.id ?? i + 1,
      role: h.role,
      text: user ? user.text : (h.content || h.text || ''),
      // Only server-signed URLs; legacy images without an ownership record are not shown.
      images: user ? (h.image_urls || []) : undefined,
      imageIds: user ? user.images : undefined,
      helpful: h.helpful ?? null,
      saved: h.id != null,
      ...(user ? {} : {
        sources: (h.sources || []).map(s => ({ file: s.source_title || s.file, page: s.page, file_url: s.file_url })),
        verified: h.verified ?? undefined,
        verificationReason: h.verification_reason || undefined,
        redacted: h.redacted || undefined,
        stopped: h.stopped || undefined,
      }),
    };
  });
}

const ChatMessage = React.memo(function ChatMessage({ msg, feedbackLoading, onFeedback, onOpenSource, onCopy, isStreaming, onRegenerate, onChip }: {
  msg: Msg;
  feedbackLoading: boolean;
  onFeedback: (msgId: string | number, helpful: boolean) => void;
  onOpenSource: (path: string, page?: number) => void;
  onCopy: (text: string) => void;
  isStreaming?: boolean;
  onRegenerate?: () => void;
  onChip?: (text: string) => void;
}) {
  const text = msg.text || '';
  const done = msg.role === 'assistant' && !isStreaming;
  return (
    <div className={`${styles.messageBubble} ${styles[msg.role]} ${isStreaming ? styles.streaming : ''}`}>
      <div className={styles.assistantContent}>
        {msg.images && msg.images.length > 0 && (
          <div className={styles.msgImages}>
            {msg.images.map(url => (
              // eslint-disable-next-line @next/next/no-img-element
              <img key={url} src={url} alt="Uploaded" className={styles.msgImage} />
            ))}
          </div>
        )}
        {msg.role === 'assistant' && msg.thinkingText && (
          <details className={styles.thinkingBlock}>
            <summary className={styles.thinkingSummary}>
              <ChevronDown size={14} className={styles.thinkingChevron} />
              Show reasoning
            </summary>
            <div className={styles.thinkingContent}>{msg.thinkingText}</div>
          </details>
        )}
        {isStreaming && !text ? (
          <div className={styles.typingIndicator} aria-label="Generating answer">
            <span /><span /><span />
          </div>
        ) : text ? (
          <div className={styles.msgText}>
            <ReactMarkdown remarkPlugins={REMARK_PLUGINS} rehypePlugins={REHYPE_PLUGINS} components={MARKDOWN_COMPONENTS}>
              {cite(normalizeMath(text))}
            </ReactMarkdown>
          </div>
        ) : null}
        {msg.sources && msg.sources.length > 0 && (
          <div className={styles.sourcesBlock}>
            <span className={styles.sourcesLabel}>Sources:</span>
            {msg.sources.map((s, i) => (
              s.file_url ? (
                <button key={i} type="button" className={styles.sourceChip} onClick={() => onOpenSource(s.file_url!, s.page)}>
                  <FileText size={12} /> {s.file || s.source_title}, p.{s.page}
                </button>
              ) : (
                <span key={i} className={styles.sourceChip}>
                  <FileText size={12} /> {s.file || s.source_title}, p.{s.page}
                </span>
              )
            ))}
          </div>
        )}
        {msg.redacted && (
          <div className={styles.unverifiedBanner} role="status">
            <span>Parts of this answer were held back so you can work them out yourself. Ask for a hint if you get stuck.</span>
          </div>
        )}
        {msg.verified === false && (
          <div className={styles.unverifiedBanner} role="status">
            <AlertTriangle size={16} className={styles.bannerIcon} aria-hidden="true" />
            <span>This answer may not be based on your course materials. {msg.verificationReason}</span>
          </div>
        )}
        {done && msg.error && (
          <div className={styles.errorBanner} role="alert">
            <AlertTriangle size={16} className={styles.bannerIcon} aria-hidden="true" />
            <span className={styles.errorText}>{msg.error}</span>
            {onRegenerate && (
              <button type="button" className={styles.retryBtn} onClick={onRegenerate}>
                <RefreshCw size={14} /> Retry
              </button>
            )}
          </div>
        )}
        {done && text && !msg.error && (
          <div className={styles.msgActions}>
            {msg.stopped && <span className={styles.stoppedLabel}>Stopped</span>}
            {onRegenerate && (
              <button type="button" className={styles.msgActionBtn} onClick={onRegenerate}>
                <RefreshCw size={14} /> Regenerate
              </button>
            )}
            <button type="button" className={styles.msgActionBtn} onClick={() => onCopy(text)}><Copy size={14} /> Copy</button>
            {msg.saved && (
              <>
                <button type="button" className={`${styles.msgActionBtn} ${msg.helpful === true ? styles.msgActionActive : ''}`} onClick={() => onFeedback(msg.id, true)} disabled={feedbackLoading} aria-pressed={msg.helpful === true}>
                  <ThumbsUp size={14} /> Helpful
                </button>
                <button type="button" className={`${styles.msgActionBtn} ${msg.helpful === false ? styles.msgActionActive : ''}`} onClick={() => onFeedback(msg.id, false)} disabled={feedbackLoading} aria-pressed={msg.helpful === false}>
                  <ThumbsDown size={14} /> Not helpful
                </button>
              </>
            )}
          </div>
        )}
        {done && text && !msg.error && !msg.stopped && onChip && (
          <div className={styles.chipRow}>
            {CHIP_SUGGESTIONS.map(c => (
              <button type="button" key={c} className={styles.chipBtn} onClick={() => onChip(c)}>{c}</button>
            ))}
          </div>
        )}
      </div>
    </div>
  );
});

/** Bloom-level picker. Opens upward from the composer, keyboard and screen-reader friendly. */
function BloomPicker({ value, onChange }: { value: number | null; onChange: (level: number | null) => void }) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const rootRef = useRef<HTMLDivElement>(null);
  const toggleRef = useRef<HTMLButtonElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const listId = 'bloom-listbox';

  const openMenu = useCallback((index?: number) => {
    setActive(index ?? Math.max(0, BLOOM_OPTIONS.indexOf(value)));
    setOpen(true);
  }, [value]);

  const close = useCallback((refocus: boolean) => {
    setOpen(false);
    if (refocus) toggleRef.current?.focus();
  }, []);

  const choose = useCallback((index: number) => {
    onChange(BLOOM_OPTIONS[index]);
    close(true);
  }, [onChange, close]);

  useEffect(() => {
    if (!open) return;
    listRef.current?.focus();
    const onDown = (e: MouseEvent | TouchEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) close(false);
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('touchstart', onDown);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('touchstart', onDown);
    };
  }, [open, close]);

  useEffect(() => {
    if (!open) return;
    listRef.current?.querySelector<HTMLElement>(`[data-index="${active}"]`)?.scrollIntoView({ block: 'nearest' });
  }, [open, active]);

  const onListKeyDown = (e: React.KeyboardEvent) => {
    const last = BLOOM_OPTIONS.length - 1;
    switch (e.key) {
      case 'ArrowDown': e.preventDefault(); setActive(a => Math.min(last, a + 1)); break;
      case 'ArrowUp': e.preventDefault(); setActive(a => Math.max(0, a - 1)); break;
      case 'Home': e.preventDefault(); setActive(0); break;
      case 'End': e.preventDefault(); setActive(last); break;
      case 'Enter':
      case ' ': e.preventDefault(); choose(active); break;
      case 'Escape': e.preventDefault(); close(true); break;
      case 'Tab': close(false); break;
    }
  };

  const onToggleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
      e.preventDefault();
      openMenu();
    }
  };

  return (
    <div className={styles.bloomSelector} ref={rootRef}>
      <button
        ref={toggleRef}
        type="button"
        className={styles.bloomToggle}
        onClick={() => (open ? close(false) : openMenu())}
        onKeyDown={onToggleKeyDown}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-label={`Bloom level: ${bloomLabel(value)}`}
      >
        {bloomLabel(value)}
        <ChevronDown size={14} className={open ? styles.bloomChevronOpen : undefined} />
      </button>
      {open && (
        <ul
          ref={listRef}
          id={listId}
          role="listbox"
          tabIndex={-1}
          aria-label="Bloom level"
          aria-activedescendant={`bloom-opt-${active}`}
          className={styles.bloomDropdown}
          onKeyDown={onListKeyDown}
        >
          {BLOOM_OPTIONS.map((level, i) => {
            const selected = level === value;
            return (
              <li
                key={i}
                id={`bloom-opt-${i}`}
                data-index={i}
                role="option"
                aria-selected={selected}
                className={`${styles.bloomOption} ${i === active ? styles.bloomOptionActive : ''} ${selected ? styles.bloomOptionSelected : ''}`}
                onMouseEnter={() => setActive(i)}
                onMouseDown={e => e.preventDefault()}
                onClick={() => choose(i)}
              >
                <span>{level ? bloomLabel(level) : 'Auto (detect)'}</span>
                {selected && <Check size={14} aria-hidden="true" />}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

export default function CourseDetailPage({ params }: { params: Promise<{ code: string }> }) {
  const { showToast } = useToast();
  const router = useRouter();
  const queryClient = useQueryClient();
  const { code } = use(params);
  const [course, setCourse] = useState<Course | null>(null);
  const [loadError, setLoadError] = useState<LoadError | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [studentMap, setStudentMap] = useState<StudentCourseMap | null>(null);
  const [messages, setMessages] = useState<Msg[]>([]);
  const [inputValue, setInputValue] = useState('');
  const [streaming, setStreaming] = useState(false);
  const [loading, setLoading] = useState(true);
  // History failure is non-fatal: the course still loads and the chat shows an inline retry.
  const [historyError, setHistoryError] = useState(false);
  const [bloomLevel, setBloomLevel] = useState<number | null>(null);
  const [imageIds, setImageIds] = useState<string[]>([]);
  const [imagePreviews, setImagePreviews] = useState<{ id: string; url: string; signedUrl: string | null; name: string }[]>([]);
  const [uploading, setUploading] = useState(false);
  const [feedbackLoading, setFeedbackLoading] = useState<Record<string | number, boolean>>({});
  const [sourcesOpen, setSourcesOpen] = useState(false);
  const chatBodyRef = useRef<HTMLDivElement>(null);
  const stickToBottomRef = useRef(true);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const wsRef = useRef<{ close: () => void; cancel: () => void } | null>(null);
  const busyRef = useRef(false);
  const sessionRequestRef = useRef(0);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [selectedDocs, setSelectedDocs] = useState<string[]>([]);
  const [selectedTopics, setSelectedTopics] = useState<string[]>([]);

  useEffect(() => {
    if (!code) return;
    const controller = new AbortController();
    Promise.all([
      coursesApi.get(code),
      chatApi.listSessions(code).catch(() => [] as ChatSession[]),
      coursesApi.getStudentMap(code).catch(() => null),
    ])
      .then(async ([courseData, courseSessions, map]) => {
        if (controller.signal.aborted) return;
        let sessionId = courseSessions[0]?.session_id;
        if (!sessionId) {
          sessionId = (await chatApi.createSession(code)).session_id;
        }
        if (controller.signal.aborted) return;
        let history: ApiChatMessage[] | null = null;
        try {
          history = await chatApi.getHistory(code, sessionId);
        } catch {
          history = null;
        }
        if (controller.signal.aborted) return;
        setCourse(courseData);
        setStudentMap(map);
        setSessions(courseSessions);
        setActiveSessionId(sessionId);
        stickToBottomRef.current = true;
        setHistoryError(history === null);
        setMessages(history ? historyMessages(history) : []);
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        const status = axios.isAxiosError(err) ? err.response?.status : undefined;
        if (status === 404) {
          setLoadError({ kind: 'not-found', message: `There is no course with the code "${code}".` });
        } else if (status === 403) {
          setLoadError({ kind: 'forbidden', message: "You're not enrolled in this course." });
        } else {
          setLoadError({ kind: 'other', message: getErrorMessage(err, "Couldn't load this course.") });
        }
      })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [code, reloadKey]);

  const { data: structuredTopics = [] } = useQuery({
    queryKey: ['topics', code],
    queryFn: () => coursesApi.getStructuredTopics(code),
    staleTime: 30_000,
    enabled: !!course,
  });

  // Approved curriculum only; drafts never reach students.
  const { data: curriculum } = useQuery({
    queryKey: ['curriculum', code],
    queryFn: () => coursesApi.getCurriculum(code),
    staleTime: 60_000,
    enabled: !!course,
  });
  const [showCurriculum, setShowCurriculum] = useState(false);

  // Topic checkboxes grouped by module (topics from before modules existed form one group).
  const topicGroups = React.useMemo(() => {
    const groups: { key: string; label: string; topics: typeof structuredTopics }[] = [];
    for (const t of structuredTopics) {
      const key = t.module_no != null ? String(t.module_no) : 'other';
      let g = groups.find(x => x.key === key);
      if (!g) {
        const title = curriculum?.modules.find(m => m.module_no === t.module_no)?.title;
        const label = t.module_no != null ? `Module ${t.module_no}${title ? `: ${title}` : ''}` : '';
        g = { key, label, topics: [] };
        groups.push(g);
      }
      g.topics.push(t);
    }
    return groups;
  }, [structuredTopics, curriculum]);

  // Follow new content only while the student is already at the bottom, and only
  // scroll the message list itself (never the page).
  useLayoutEffect(() => {
    const el = chatBodyRef.current;
    if (el && stickToBottomRef.current) el.scrollTop = el.scrollHeight;
  }, [messages, loading]);

  const handleChatScroll = useCallback(() => {
    const el = chatBodyRef.current;
    if (!el) return;
    stickToBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < STICK_THRESHOLD;
  }, []);

  // Auto-grow the composer up to MAX_INPUT_LINES, then scroll inside it.
  useLayoutEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = 'auto';
    const lineHeight = parseFloat(getComputedStyle(el).lineHeight) || 24;
    const max = lineHeight * MAX_INPUT_LINES;
    el.style.height = `${Math.min(el.scrollHeight, max)}px`;
    el.style.overflowY = el.scrollHeight > max ? 'auto' : 'hidden';
  }, [inputValue]);

  /** Bumped by every optimistic session-list update, so an older list fetch can't overwrite it. */
  const sessionsVersionRef = useRef(0);

  const refreshSessions = useCallback(async () => {
    const version = sessionsVersionRef.current;
    try {
      const next = await chatApi.listSessions(code);
      if (version === sessionsVersionRef.current) setSessions(next);
    } catch {}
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
      } as ChatSession;
      return [entry, ...prev.filter(s => s.session_id !== sessionId)];
    });
  }, []);

  const openSession = useCallback(async (sessionId: string) => {
    if (streaming) return;
    const requestId = ++sessionRequestRef.current;
    setActiveSessionId(sessionId);
    setLoading(true);
    let next: Msg[] = [];
    let failed = false;
    try {
      next = historyMessages(await chatApi.getHistory(code, sessionId));
    } catch {
      failed = true;
    }
    if (requestId !== sessionRequestRef.current) return;
    stickToBottomRef.current = true;
    setHistoryError(failed);
    setMessages(next);
    setLoading(false);
  }, [code, streaming]);

  const handleNewSession = useCallback(async () => {
    if (streaming) return;
    try {
      const created = await chatApi.createSession(code);
      sessionRequestRef.current++;
      setActiveSessionId(created.session_id);
      setMessages([]);
      setHistoryError(false);
    } catch (err) {
      showToast(getErrorMessage(err, 'Failed to start a new chat'), 'error');
    }
  }, [code, streaming, showToast]);

  const handleDeleteSession = useCallback(async (sessionId: string) => {
    if (streaming || !window.confirm('Delete this conversation?')) return;
    try {
      await chatApi.deleteSession(code, sessionId);
      const remaining = sessions.filter(s => s.session_id !== sessionId);
      setSessions(remaining);
      if (sessionId !== activeSessionId) return;
      if (remaining.length > 0) {
        await openSession(remaining[0].session_id);
      } else {
        const created = await chatApi.createSession(code);
        sessionRequestRef.current++;
        setActiveSessionId(created.session_id);
        setMessages([]);
        setHistoryError(false);
      }
    } catch (err) {
      showToast(getErrorMessage(err, 'Failed to delete conversation'), 'error');
    }
  }, [activeSessionId, code, openSession, sessions, showToast, streaming]);

  const handleImageSelect = useCallback(async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (fileInputRef.current) fileInputRef.current.value = '';
    if (!file || !activeSessionId) return;
    if (!['image/jpeg', 'image/png'].includes(file.type)) {
      showToast('Only JPEG or PNG images can be attached.', 'error');
      return;
    }
    if (file.size > MAX_IMAGE_BYTES) {
      showToast('Images must be 5 MB or smaller.', 'error');
      return;
    }
    setUploading(true);
    try {
      const { image_id: imageId, url: signedUrl } = await chatApi.uploadImage(file, code, activeSessionId);
      setImageIds(prev => [...prev, imageId]);
      setImagePreviews(prev => [...prev, { id: imageId, url: URL.createObjectURL(file), signedUrl, name: file.name }]);
    } catch (err) {
      showToast(getErrorMessage(err, 'Image upload failed. Use a JPEG or PNG under 5MB and try again.'), 'error');
    }
    setUploading(false);
  }, [activeSessionId, code, showToast]);

  const removeImage = useCallback((id: string) => {
    setImageIds(prev => prev.filter(i => i !== id));
    setImagePreviews(prev => {
      prev.filter(x => x.id === id).forEach(x => URL.revokeObjectURL(x.url));
      return prev.filter(x => x.id !== id);
    });
  }, []);

  useEffect(() => {
    return () => wsRef.current?.close();
  }, []);

  /** Append the question and an empty answer bubble, then stream the answer into it. */
  const startStream = useCallback((userText: string, images: string[], imageUrls: string[]) => {
    if (!activeSessionId) return;
    const userMsg: Msg = { id: crypto.randomUUID(), role: 'user', text: userText, images: [...imageUrls], imageIds: [...images] };
    const assistantId = crypto.randomUUID();
    stickToBottomRef.current = true;
    setMessages(prev => [...prev, userMsg, { id: assistantId, role: 'assistant', text: '', thinkingText: '' }]);
    bumpSession(activeSessionId, 1, userText);
    setStreaming(true);
    busyRef.current = true;

    const update = (fn: (m: Msg) => Msg) =>
      setMessages(prev => prev.map(m => (m.id === assistantId ? fn(m) : m)));
    let finished = false;
    const finish = () => {
      finished = true;
      busyRef.current = false;
      setStreaming(false);
    };

    wsRef.current?.close();
    const handle = chatApi.queryWebSocket(
      {
        question: userText, course_code: code, session_id: activeSessionId,
        bloom_level: bloomLevel, image_ids: images.length > 0 ? images : undefined,
        // No ticks means "all course materials"; ticks narrow the search.
        source_titles: selectedDocs.length > 0 ? selectedDocs : undefined,
        topics: selectedTopics.length > 0 ? selectedTopics : undefined,
      },
      {
        onThinking: (content) => {
          if (!finished) update(m => ({ ...m, thinkingText: (m.thinkingText || '') + content }));
        },
        onContent: (content) => {
          if (!finished) update(m => ({ ...m, text: (m.text || '') + content }));
        },
        // Output guardrails rewrote an already-streamed answer.
        onReplace: (content) => {
          if (!finished) update(m => ({ ...m, text: content }));
        },
        onMetadata: (meta) => {
          if (finished) return;
          update(m => ({
            ...m,
            sources: ((meta.cited_sources || meta.sources || []) as Array<Record<string, unknown>>).map(s => ({ file: (s.source_title || s.file) as string, page: s.page as number, file_url: s.file_url as string })),
            verified: meta.verified as boolean,
            verificationReason: meta.verification_reason as string,
            redacted: meta.redacted as boolean,
          }));
        },
        onDone: (messageId, rewards) => {
          if (finished) return;
          finish();
          handle.close();
          announceBadges(showToast, rewards?.new_badges);
          if (rewards) refreshRewards(queryClient);
          setMessages(prev => prev.map(m => {
            if (m.id !== assistantId) return m;
            if (!m.text) return { ...m, error: 'No answer was returned. Please try again.' };
            return messageId ? { ...m, id: messageId, saved: true } : m;
          }));
          refreshSessions();
        },
        onCancel: () => {
          if (finished) return;
          finish();
          refreshSessions();  // a stopped turn is not saved
          setMessages(prev => prev.flatMap(m => {
            if (m.id !== assistantId) return [m];
            return m.text ? [{ ...m, stopped: true }] : [];
          }));
        },
        // The server kept the partial answer (#165): adopt its id so feedback and Regenerate use it.
        onStopped: (messageId) => {
          setMessages(prev => prev.map(m => (m.id === assistantId ? { ...m, id: messageId, saved: true } : m)));
          refreshSessions();
        },
        onError: (err) => {
          if (finished) return;
          finish();
          // Limit errors ("busy", "rate_limited") keep the socket open server-side; this question
          // was not accepted, so show it inline with Retry like any other failure.
          update(m => ({ ...m, error: getErrorMessage(err, 'Something went wrong while answering.') }));
          refreshSessions();  // a failed turn is not saved
        },
      },
    );
    wsRef.current = handle;
  }, [code, activeSessionId, bloomLevel, selectedDocs, selectedTopics, refreshSessions, bumpSession, showToast, queryClient]);

  const handleSend = useCallback((overrideText?: string) => {
    const userText = overrideText ?? inputValue;
    if ((!userText.trim() && imageIds.length === 0) || busyRef.current || !course || !activeSessionId) return;
    setInputValue('');
    setImageIds([]);
    const imageUrls = imagePreviews.map(p => p.signedUrl).filter((u): u is string => !!u);
    setImagePreviews(prev => { prev.forEach(p => URL.revokeObjectURL(p.url)); return []; });
    startStream(userText, imageIds, imageUrls);
  }, [inputValue, imageIds, imagePreviews, course, activeSessionId, startStream]);

  const handleOpenSource = useCallback((path: string, page?: number) => {
    openAuthenticatedFile(path, page).catch((err) => showToast(getErrorMessage(err, 'Failed to open PDF'), 'error'));
  }, [showToast]);

  const handleCopy = useCallback((text: string) => {
    navigator.clipboard.writeText(text)
      .then(() => showToast('Copied to clipboard', 'success'))
      .catch(() => showToast('Failed to copy', 'error'));
  }, [showToast]);

  const handleFeedback = useCallback(async (msgId: string | number, helpful: boolean) => {
    if (feedbackLoading[msgId]) return;
    setFeedbackLoading(prev => ({ ...prev, [msgId]: true }));
    try {
      await chatApi.messageFeedback(msgId, helpful);
      setMessages(prev => prev.map(m => m.id === msgId ? { ...m, helpful } : m));
      showToast('Feedback recorded', 'success');
    } catch (err) {
      showToast(getErrorMessage(err, 'Failed to record feedback'), 'error');
    }
    setFeedbackLoading(prev => ({ ...prev, [msgId]: false }));
  }, [feedbackLoading, showToast]);

  /** Regenerate / Retry: drop the last question + answer (server copy too) and ask again. */
  const handleRegenerate = useCallback(async () => {
    if (busyRef.current || !course || !activeSessionId) return;
    const lastIdx = messages.length - 1;
    const lastAssistant = messages[lastIdx];
    if (!lastAssistant || lastAssistant.role !== 'assistant') return;
    let userIdx = lastIdx - 1;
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
      bumpSession(activeSessionId, -2);  // the saved question + answer are gone; startStream re-adds one
    }
    setMessages(prev => prev.slice(0, userIdx));
    startStream(question.text || '', question.imageIds || [], question.images || []);
  }, [messages, course, activeSessionId, startStream, bumpSession, showToast]);

  const handleChip = useCallback((text: string) => {
    handleSend(text);
  }, [handleSend]);

  const handleStop = useCallback(() => {
    wsRef.current?.cancel();
  }, []);

  const handleBack = useCallback(() => {
    if (window.history.length > 1) router.back();
    else router.push('/student/dashboard');
  }, [router]);

  const breadcrumbs = [
    { label: 'Dashboard', href: '/student/dashboard' },
    { label: course?.course_name || code }
  ];

  const materials = course ? (course.documents || []).map((d, i) => ({
    id: i,
    name: d.name,
    file_url: d.file_url,
    meta: d.doc_type === 'curriculum' ? 'Curriculum' : d.file_size ? `${(d.file_size / 1024).toFixed(0)} KB` : 'Material',
  })) : [];

  const masteryPct = studentMap ? Math.round(studentMap.overall_mastery * 100) : 0;
  const nextTopic = studentMap?.next?.[0];
  const nextTopicName = nextTopic
    ? studentMap?.topics?.find(t => t.topic_id === nextTopic.topic_id)?.topic_name
    : undefined;

  // A freshly created conversation has no messages yet, so the server doesn't list it.
  const visibleSessions: ChatSession[] = activeSessionId && !sessions.some(s => s.session_id === activeSessionId)
    ? [{ session_id: activeSessionId, title: 'New chat', message_count: 0 } as ChatSession, ...sessions]
    : sessions;

  const filterCount = selectedDocs.length + selectedTopics.length;
  const scopeLabel = filterCount === 0
    ? 'All course materials'
    : [
        selectedDocs.length ? `${selectedDocs.length} document${selectedDocs.length === 1 ? '' : 's'}` : '',
        selectedTopics.length ? `${selectedTopics.length} topic${selectedTopics.length === 1 ? '' : 's'}` : '',
      ].filter(Boolean).join(', ');
  const clearFilters = () => { setSelectedDocs([]); setSelectedTopics([]); };

  if (loadError) {
    return (
      <AppShell navRole="student" activeNavKey="dashboard" topBarVariant="breadcrumbBack"
        breadcrumbs={[{ label: 'Dashboard', href: '/student/dashboard' }, { label: code }]} onBack={handleBack}>
        <div className={styles.loadError} role="alert">
          <h2 className={styles.courseTitle}>
            {loadError.kind === 'not-found' ? 'Course not found' : loadError.kind === 'forbidden' ? 'No access to this course' : "Couldn't load this course"}
          </h2>
          <p className={styles.courseMeta}>{loadError.message}</p>
          <div className={styles.loadErrorActions}>
            {loadError.kind === 'other' && (
              <button type="button" className={styles.retryBtn} onClick={() => { setLoadError(null); setLoading(true); setReloadKey(k => k + 1); }}>
                <RefreshCw size={14} /> Try again
              </button>
            )}
            <Link href="/student/dashboard" className={styles.retryBtn}>Back to dashboard</Link>
          </div>
        </div>
      </AppShell>
    );
  }

  return (
    <AppShell
      navRole="student"
      activeNavKey="dashboard"
      topBarVariant="breadcrumbBack"
      breadcrumbs={breadcrumbs}
      onBack={handleBack}
    >
      <div className={styles.layout}>
        <button
          type="button"
          className={styles.panelToggle}
          onClick={() => setSourcesOpen(o => !o)}
          aria-expanded={sourcesOpen}
          aria-controls="course-panel"
        >
          <ListChecks size={16} />
          <span className={styles.panelToggleText}>Conversations &amp; sources · {scopeLabel}</span>
          <ChevronDown size={16} className={sourcesOpen ? styles.bloomChevronOpen : undefined} />
        </button>
        <aside id="course-panel" className={`${styles.materialsPanel} ${sourcesOpen ? '' : styles.panelCollapsed}`}>
          <div className={styles.courseHeader}>
            <h2 className={styles.courseTitle}>{course?.course_name || code}</h2>
            <p className={styles.courseMeta}>{course?.description || ''}</p>
          </div>

          <div className={styles.masteryBlock}>
            <div className={styles.masteryRow}>
              <span className={styles.masteryLabel}>Course Mastery</span>
              <span className={styles.masteryValue}>{studentMap ? `${masteryPct}%` : '—'}</span>
            </div>
            <ProgressBar percent={masteryPct} showGradient />
            <p className={styles.nextItem}>
              <Zap size={14} className={styles.zapIcon} />
              {nextTopicName ? `Next: ${nextTopicName}` : 'Next: Ask the AI assistant a question'}
            </p>
          </div>

          <div className={styles.sessionsBlock}>
            <div className={styles.sessionsHeader}>
              <h3 className={styles.materialsTitle}>
                <MessageSquare size={16} />
                <span>Conversations</span>
              </h3>
              <button type="button" className={styles.newChatBtn} onClick={handleNewSession} disabled={streaming} title="New chat" aria-label="New chat">
                <Plus size={16} />
              </button>
            </div>
            {visibleSessions.length === 0 ? (
              <p className={styles.sessionEmpty}>No conversations yet.</p>
            ) : (
              visibleSessions.map(session => (
                <div key={session.session_id} className={`${styles.sessionItem} ${session.session_id === activeSessionId ? styles.sessionActive : ''}`}>
                  <button type="button" className={styles.sessionOpen} onClick={() => openSession(session.session_id)} disabled={streaming}
                    title={session.title} aria-current={session.session_id === activeSessionId ? 'true' : undefined}>
                    <span className={styles.sessionTitle}>{session.title}</span>
                    <span className={styles.sessionMeta}>
                      {session.message_count} message{session.message_count === 1 ? '' : 's'}
                      {session.updated_at ? ` · ${new Date(session.updated_at).toLocaleDateString()}` : ''}
                    </span>
                  </button>
                  {session.message_count > 0 && (
                    <button type="button" className={styles.sessionDelete} onClick={() => handleDeleteSession(session.session_id)} disabled={streaming} title="Delete conversation" aria-label="Delete conversation">
                      <Trash2 size={14} />
                    </button>
                  )}
                </div>
              ))
            )}
          </div>

          <div className={styles.materialsList}>
            <h3 className={styles.materialsTitle}>
              <FileText size={16} />
              <span>Documents</span>
            </h3>
            {materials.length === 0 ? (
              <p className={styles.matEmpty}>No materials uploaded yet.</p>
            ) : (
              <>
                <p className={styles.filterHint}>Leave everything unticked to use all materials.</p>
                <label className={styles.sourceItem}>
                  <input
                    type="checkbox"
                    className={styles.sourceCheckbox}
                    checked={selectedDocs.length === materials.length && materials.length > 0}
                    onChange={() => {
                      if (selectedDocs.length === materials.length) {
                        setSelectedDocs([]);
                      } else {
                        setSelectedDocs(materials.map(m => m.name));
                      }
                    }}
                  />
                  <span className={styles.selectAllLabel}>Select all</span>
                </label>
                {materials.map(mat => (
                  <label key={mat.id} className={styles.sourceItem}>
                    <input
                      type="checkbox"
                      className={styles.sourceCheckbox}
                      checked={selectedDocs.includes(mat.name)}
                      onChange={() => {
                        setSelectedDocs(prev =>
                          prev.includes(mat.name)
                            ? prev.filter(n => n !== mat.name)
                            : [...prev, mat.name]
                        );
                      }}
                    />
                    <span className={styles.sourceName} title={mat.name}>{mat.name}</span>
                    {mat.file_url && (
                      <button
                        type="button"
                        className={styles.sourceLink}
                        aria-label={`Open ${mat.name}`}
                        title="Open document"
                        onClick={e => { e.preventDefault(); e.stopPropagation(); handleOpenSource(mat.file_url!, 1); }}
                      >
                        <ExternalLink size={14} />
                      </button>
                    )}
                  </label>
                ))}
              </>
            )}
          </div>

          {structuredTopics.length > 0 && (
            <div className={styles.materialsList}>
              <h3 className={styles.materialsTitle}>
                <BookOpen size={16} />
                <span>Topics</span>
                {curriculum?.has_curriculum && (
                  <button type="button" className={styles.curriculumBtn} onClick={() => setShowCurriculum(true)}>
                    View curriculum
                  </button>
                )}
              </h3>
              <label className={styles.sourceItem}>
                <input
                  type="checkbox"
                  className={styles.sourceCheckbox}
                  checked={selectedTopics.length === structuredTopics.length}
                  onChange={() => {
                    if (selectedTopics.length === structuredTopics.length) {
                      setSelectedTopics([]);
                    } else {
                      setSelectedTopics(structuredTopics.map(t => t.topic_name));
                    }
                  }}
                />
                <span className={styles.selectAllLabel}>Select all</span>
              </label>
              {topicGroups.map(group => (
                <React.Fragment key={group.key}>
                  {group.label && <div className={styles.moduleLabel}>{group.label}</div>}
                  {group.topics.map((topic, i) => (
                    <label key={`${i}-${topic.topic_name}`} className={styles.sourceItem}>
                      <input
                        type="checkbox"
                        className={styles.sourceCheckbox}
                        checked={selectedTopics.includes(topic.topic_name)}
                        onChange={() => {
                          setSelectedTopics(prev =>
                            prev.includes(topic.topic_name)
                              ? prev.filter(n => n !== topic.topic_name)
                              : [...prev, topic.topic_name]
                          );
                        }}
                      />
                      <span className={styles.sourceName} title={topic.topic_name}>{topic.topic_name}</span>
                    </label>
                  ))}
                </React.Fragment>
              ))}
            </div>
          )}
        </aside>

        <Modal isOpen={showCurriculum} onClose={() => setShowCurriculum(false)} title={`${code} curriculum`}>
          {curriculum && <CurriculumView curriculum={curriculum} />}
        </Modal>

        <section className={styles.chatPanel}>
          <div className={styles.chatHeader}>
            <Sparkles size={20} className={styles.sparkleIcon} />
            <h2 className={styles.chatTitle}>AI Study Assistant</h2>
          </div>

          <div className={styles.chatBody} ref={chatBodyRef} onScroll={handleChatScroll}>
            {loading ? (
              <div style={{ padding: 'var(--space-6)', display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
                <div style={{ height: 48, borderRadius: 'var(--radius-md)', background: 'var(--color-surface-container)', animation: 'pulse 1.5s infinite', width: '60%' }} />
                <div style={{ height: 48, borderRadius: 'var(--radius-md)', background: 'var(--color-surface-container)', animation: 'pulse 1.5s infinite', width: '40%' }} />
                <div style={{ height: 48, borderRadius: 'var(--radius-md)', background: 'var(--color-surface-container)', animation: 'pulse 1.5s infinite', width: '50%' }} />
              </div>
            ) : historyError && messages.length === 0 && activeSessionId ? (
              <div className={styles.errorBanner} role="alert">
                <AlertTriangle size={16} className={styles.bannerIcon} aria-hidden="true" />
                <span className={styles.errorText}>Couldn&apos;t load this conversation&apos;s history.</span>
                <button type="button" className={styles.retryBtn} onClick={() => openSession(activeSessionId)}>
                  <RefreshCw size={14} /> Retry
                </button>
              </div>
            ) : messages.length === 0 ? (
              <p className={styles.msgText}>Ask a question about your course materials.</p>
            ) : (
              messages.map((msg, idx) => {
                const isLast = idx === messages.length - 1;
                return (
                  <ChatMessage key={msg.id} msg={msg} feedbackLoading={!!feedbackLoading[msg.id]} onFeedback={handleFeedback}
                    onOpenSource={handleOpenSource} onCopy={handleCopy}
                    isStreaming={streaming && isLast && msg.role === 'assistant'}
                    onRegenerate={isLast && msg.role === 'assistant' && !streaming ? handleRegenerate : undefined}
                    onChip={isLast && msg.role === 'assistant' && !streaming ? handleChip : undefined} />
                );
              })
            )}
          </div>

          <div className={styles.chatInputArea}>
            <div className={styles.composerBar}>
              <BloomPicker value={bloomLevel} onChange={setBloomLevel} />
              <span className={styles.scopeHint}>
                Searching: {scopeLabel}
                {filterCount > 0 && (
                  <button type="button" className={styles.scopeClear} onClick={clearFilters}>Use all</button>
                )}
              </span>
            </div>
            {imagePreviews.length > 0 && (
              <div className={styles.previewRow}>
                {imagePreviews.map(p => (
                  <div key={p.id} className={styles.previewChip}>
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img src={p.url} alt={p.name} className={styles.previewThumb} />
                    <button type="button" className={styles.previewRemove} onClick={() => removeImage(p.id)} aria-label={`Remove ${p.name}`} title="Remove image"><X size={14} /></button>
                  </div>
                ))}
              </div>
            )}
            <div className={styles.inputWrapper}>
              <textarea
                ref={inputRef}
                className={styles.chatInput}
                placeholder="Ask about your course materials..."
                aria-label="Ask a question"
                value={inputValue}
                onChange={(e) => setInputValue(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                    e.preventDefault();
                    handleSend();
                  }
                }}
                rows={1}
                disabled={!course}
              />
              <input ref={fileInputRef} type="file" accept="image/jpeg,image/png" hidden onChange={handleImageSelect} />
              <button
                type="button"
                className={styles.imageBtn}
                onClick={() => fileInputRef.current?.click()}
                disabled={streaming || uploading || imageIds.length >= 5 || !activeSessionId}
                aria-label={uploading ? 'Uploading image' : 'Attach image'}
                title={imageIds.length >= 5 ? 'Up to 5 images per question' : 'Attach image (JPEG or PNG, up to 5 MB)'}
              >
                {uploading ? <RefreshCw size={18} className={styles.spin} /> : <ImageIcon size={18} />}
              </button>
              <button
                type="button"
                className={`${styles.sendBtn} ${streaming ? styles.stopActive : (inputValue.trim() || imageIds.length > 0) ? styles.sendActive : ''}`}
                onClick={streaming ? handleStop : () => handleSend()}
                disabled={streaming ? false : (!inputValue.trim() && imageIds.length === 0) || !course}
                aria-label={streaming ? 'Stop generating' : 'Send message'}
              >
                {streaming ? <Square size={18} /> : <Send size={18} />}
              </button>
            </div>
            <p className={styles.disclaimer}>AI responses are generated from your course materials.</p>
          </div>
        </section>
      </div>
    </AppShell>
  );
}
