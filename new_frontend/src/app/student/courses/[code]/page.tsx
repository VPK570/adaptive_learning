"use client";

import React, { useState, useRef, useEffect, useCallback, use } from 'react';
import { useRouter } from 'next/navigation';
import { FileText, Send, BookOpen, Sparkles, Copy, ThumbsUp, ThumbsDown, Zap, ChevronDown, ImageIcon, X, Square, RefreshCw, ExternalLink, MessageSquare, Plus, Trash2 } from 'lucide-react';
import dynamic from 'next/dynamic';
const ReactMarkdown = dynamic(() => import('react-markdown'), { ssr: false });
import remarkGfm from 'remark-gfm';
import { openAuthenticatedFile } from '@/lib/api/client';

const BLOOM_LABELS = ['Remember', 'Understand', 'Apply', 'Analyze', 'Evaluate', 'Create'] as const;
import AppShell from '@/app/components/AppShell';
import ProgressBar from '@/app/components/ProgressBar';
import Modal from '@/app/components/Modal';
import CurriculumView from '@/app/components/CurriculumView';
import { coursesApi } from '@/lib/api/courses';
import { chatApi, ChatSocketError } from '@/lib/api/chat';
import type { Course, ChatMessage, ChatSession, StudentCourseMap } from '@/lib/api/types';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useToast } from '@/app/components/ToastContext';
import { announceBadges } from '@/lib/rewards';
import styles from './CourseDetail.module.css';

function cite(text: string) {
  return text.replace(
    /\[(Source|Curriculum):([^\]]*)\]/g,
    (_, type, rest) => `**${type}:${rest}**`
  );
}

const CHIP_SUGGESTIONS = ['Explain further', 'Give a concrete example', 'Quiz me on this'];

function historyMessages(history: ChatMessage[]): ChatMessage[] {
  return (Array.isArray(history) ? history : []).map((h, i) => ({
    id: h.id ?? i + 1,
    role: h.role,
    text: h.role === 'user' ? (() => { try { const p = JSON.parse(h.content || ''); return p.text || ''; } catch {} return h.content || ''; })() : (h.content || h.text || ''),
    // Only server-signed URLs; legacy images without an ownership record are not shown.
    images: h.role === 'user' ? (h.image_urls || []) : undefined,
    helpful: h.helpful ?? null,
  }));
}

const ChatMessage = React.memo(function ChatMessage({ msg, feedbackLoading, onFeedback, onOpenSource, onCopy, isStreaming, onRegenerate, onChip }: {
  msg: ChatMessage;
  feedbackLoading: Record<string | number, boolean>;
  onFeedback: (msgId: string | number, helpful: boolean) => void;
  onOpenSource: (path: string, page?: number) => void;
  onCopy: (text: string) => void;
  isStreaming?: boolean;
  onRegenerate?: () => void;
  onChip?: (text: string) => void;
}) {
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
        {isStreaming && !msg.text ? (
          <div className={styles.typingIndicator}>
            <span /><span /><span />
          </div>
        ) : (
          <div className={styles.msgText}>
            <ReactMarkdown remarkPlugins={[remarkGfm]}>
              {cite(msg.text)}
            </ReactMarkdown>
          </div>
        )}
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
          <div className={styles.unverifiedBanner}>
            Parts of this answer were held back so you can work them out yourself. Ask for a hint if you get stuck.
          </div>
        )}
        {msg.verified === false && (
          <div className={styles.unverifiedBanner}>
            ⚠️ This answer may not be based on your course materials. {msg.verificationReason}
          </div>
        )}
        {msg.role === 'assistant' && msg.text && !isStreaming && (
          <div className={styles.msgActions}>
            {onRegenerate && (
              <button className={styles.msgActionBtn} onClick={onRegenerate}>
                <RefreshCw size={14} /> Regenerate
              </button>
            )}
            <button className={styles.msgActionBtn} onClick={() => onCopy(msg.text)}><Copy size={14} /> Copy</button>
            <button className={`${styles.msgActionBtn} ${msg.helpful === true ? styles.msgActionActive : ''}`} onClick={() => onFeedback(msg.id, true)} disabled={feedbackLoading[msg.id]}>
              <ThumbsUp size={14} /> {feedbackLoading[msg.id] ? '...' : 'Helpful'}
            </button>
            <button className={`${styles.msgActionBtn} ${msg.helpful === false ? styles.msgActionActive : ''}`} onClick={() => onFeedback(msg.id, false)} disabled={feedbackLoading[msg.id]}>
              <ThumbsDown size={14} /> {feedbackLoading[msg.id] ? '...' : 'Not helpful'}
            </button>
          </div>
        )}
        {msg.role === 'assistant' && msg.text && !isStreaming && onChip && (
          <div className={styles.chipRow}>
            {CHIP_SUGGESTIONS.map(c => (
              <button key={c} className={styles.chipBtn} onClick={() => onChip(c)}>{c}</button>
            ))}
          </div>
        )}
      </div>
    </div>
  );
});

export default function CourseDetailPage({ params }: { params: Promise<{ code: string }> }) {
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const router = useRouter();
  const { code } = use(params);
  const [course, setCourse] = useState<Course | null>(null);
  const [studentMap, setStudentMap] = useState<StudentCourseMap | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [inputValue, setInputValue] = useState('');
  const [streaming, setStreaming] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  // History failure is non-fatal: the course still loads and the chat shows an inline retry.
  const [historyError, setHistoryError] = useState(false);
  const [bloomLevel, setBloomLevel] = useState<number | null>(null);
  const [bloomOpen, setBloomOpen] = useState(false);
  const [imageIds, setImageIds] = useState<string[]>([]);
  const [imagePreviews, setImagePreviews] = useState<{ id: string; url: string; signedUrl: string | null; name: string }[]>([]);
  const [uploading, setUploading] = useState(false);
  const [feedbackLoading, setFeedbackLoading] = useState<Record<string | number, boolean>>({});
  const chatEndRef = useRef<HTMLDivElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const wsRef = useRef<{ close: () => void; cancel: () => void; regenerate: () => void } | null>(null);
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
        let history: ChatMessage[] | null = null;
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
        setHistoryError(history === null);
        setMessages(history ? historyMessages(history) : []);
      })
      .catch(() => {
        if (!controller.signal.aborted) setLoadError('Could not load this course.');
      })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [code, reloadKey]);

  const { data: structuredTopics = [] } = useQuery({
    queryKey: ['topics', code],
    queryFn: () => coursesApi.getStructuredTopics(code),
    staleTime: 30_000,
  });

  // Approved curriculum only; drafts never reach students.
  const { data: curriculum } = useQuery({
    queryKey: ['curriculum', code],
    queryFn: () => coursesApi.getCurriculum(code),
    staleTime: 60_000,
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

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  const refreshSessions = useCallback(async () => {
    try { setSessions(await chatApi.listSessions(code)); } catch {}
  }, [code]);

  const openSession = useCallback(async (sessionId: string) => {
    if (streaming) return;
    setActiveSessionId(sessionId);
    setLoading(true);
    try {
      setMessages(historyMessages(await chatApi.getHistory(code, sessionId)));
      setHistoryError(false);
    } catch {
      setMessages([]);
      setHistoryError(true);
    }
    setLoading(false);
  }, [code, streaming]);

  const handleNewSession = useCallback(async () => {
    if (streaming) return;
    try {
      const created = await chatApi.createSession(code);
      setActiveSessionId(created.session_id);
      setMessages([]);
      setHistoryError(false);
    } catch {
      showToast('Failed to start a new chat', 'error');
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
        setActiveSessionId(created.session_id);
        setMessages([]);
        setHistoryError(false);
      }
    } catch {
      showToast('Failed to delete conversation', 'error');
    }
  }, [activeSessionId, code, openSession, sessions, showToast, streaming]);

  const handleImageSelect = useCallback(async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || !activeSessionId) return;
    setUploading(true);
    try {
      const { image_id: imageId, url: signedUrl } = await chatApi.uploadImage(file, code, activeSessionId);
      setImageIds(prev => [...prev, imageId]);
      setImagePreviews(prev => [...prev, { id: imageId, url: URL.createObjectURL(file), signedUrl, name: file.name }]);
    } catch {
      showToast('Image upload failed. Use a JPEG or PNG under 5MB and try again.', 'error');
    }
    setUploading(false);
    if (fileInputRef.current) fileInputRef.current.value = '';
  }, [activeSessionId, code, showToast]);

  const removeImage = useCallback((id: string) => {
    setImageIds(prev => prev.filter(i => i !== id));
    setImagePreviews(prev => { const p = prev.filter(x => x.id !== id); return p; });
  }, []);

  useEffect(() => {
    return () => wsRef.current?.close();
  }, []);

  const handleSend = useCallback((overrideText?: string) => {
    const userText = overrideText ?? inputValue;
    if ((!userText.trim() && imageIds.length === 0) || streaming || !course || !activeSessionId) return;
    if (selectedDocs.length === 0 && selectedTopics.length === 0) return;
    const userMsg: ChatMessage = {
      id: crypto.randomUUID(), role: 'user', text: userText,
      images: imagePreviews.map(p => p.signedUrl).filter((u): u is string => !!u),
    };
    setMessages(prev => [...prev, userMsg]);
    setInputValue('');
    setImageIds([]);
    setImagePreviews([]);
    setStreaming(true);

    const assistantId = crypto.randomUUID();
    setMessages(prev => [...prev, { id: assistantId, role: 'assistant', text: '', thinkingText: '' }]);

    wsRef.current?.close();
    wsRef.current = chatApi.queryWebSocket(
      {
        question: userText, course_code: code, session_id: activeSessionId,
        bloom_level: bloomLevel, image_ids: imageIds.length > 0 ? imageIds : undefined,
        source_titles: selectedDocs.length > 0 ? selectedDocs : undefined,
        topics: selectedTopics.length > 0 ? selectedTopics : undefined,
      },
      {
        onThinking: (content) => {
          setMessages(prev => prev.map(m =>
            m.id === assistantId ? { ...m, thinkingText: (m.thinkingText || '') + content } : m
          ));
        },
        onContent: (content) => {
          setMessages(prev => prev.map(m =>
            m.id === assistantId ? { ...m, text: (m.text || '') + content } : m
          ));
        },
        onReplace: (content) => {
          setMessages(prev => prev.map(m => m.id === assistantId ? { ...m, text: content } : m));
        },
        onMetadata: (meta) => {
          setMessages(prev => prev.map(m =>
            m.id === assistantId
              ? {
                  ...m,
                  sources: ((meta.cited_sources || meta.sources || []) as Array<Record<string, unknown>>).map(s => ({ file: (s.source_title || s.file) as string, page: s.page as number, file_url: s.file_url as string })),
                  verified: meta.verified as boolean,
                  verificationReason: meta.verification_reason as string,
                  redacted: meta.redacted as boolean,
                }
              : m
          ));
        },
        onDone: (messageId, rewards) => {
          // Tutor XP is small and frequent, so only new badges get a toast here.
          announceBadges(showToast, rewards?.new_badges);
          if (rewards?.xp_awarded) queryClient.invalidateQueries({ queryKey: ['rewards'] });
          setMessages(prev => prev
            .filter(m => m.id !== assistantId || m.text)
            .map(m => m.id === assistantId && messageId ? { ...m, id: messageId } : m));
          setStreaming(false);
          refreshSessions();
        },
        onCancel: () => {
          setMessages(prev => prev.filter(m => m.id !== assistantId || m.text));
          setStreaming(false);
        },
        onError: (err) => {
          const limitErr = err instanceof ChatSocketError ? err : null;
          // "busy" means an answer is still streaming on this socket: leave it alone.
          if (limitErr?.code === 'busy') {
            showToast(err.message, 'error');
            return;
          }
          setMessages(prev => prev.filter(m => m.id !== assistantId || m.text));
          setStreaming(false);
          showToast(err.message || 'The answer could not be completed. Please try again.', 'error');
        },
      },
    );
  }, [inputValue, streaming, course, code, activeSessionId, imageIds, imagePreviews, bloomLevel, selectedDocs, selectedTopics, refreshSessions, showToast, queryClient]);

  const handleOpenSource = useCallback((path: string, page?: number) => {
    openAuthenticatedFile(path, page).catch(() => showToast('Failed to open PDF', 'error'));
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
    } catch {
      showToast('Failed to record feedback', 'error');
    }
    setFeedbackLoading(prev => ({ ...prev, [msgId]: false }));
  }, [feedbackLoading, showToast]);

  const handleRegenerate = useCallback(() => {
    if (streaming || !wsRef.current) return;
    const lastAssistant = [...messages].reverse().find(m => m.role === 'assistant');
    if (!lastAssistant) return;
    setMessages(prev => prev.map(m =>
      m.id === lastAssistant.id ? { ...m, text: '', thinkingText: '', sources: undefined } : m
    ));
    setStreaming(true);
    wsRef.current.regenerate();
  }, [streaming, messages]);

  const handleChip = useCallback((text: string) => {
    handleSend(text);
  }, [handleSend]);

  const handleStop = useCallback(() => {
    wsRef.current?.cancel();
  }, []);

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

  return (
    <AppShell
      navRole="student"
      activeNavKey="courses"
      topBarVariant="breadcrumbBack"
      breadcrumbs={breadcrumbs}
      onBack={() => router.back()}
    >
      <div className={styles.layout}>
        <aside className={styles.materialsPanel}>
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
              <button className={styles.newChatBtn} onClick={handleNewSession} disabled={streaming} title="New chat" aria-label="New chat">
                <Plus size={16} />
              </button>
            </div>
            {sessions.length === 0 ? (
              <p className={styles.sessionEmpty}>No conversations yet.</p>
            ) : (
              sessions.map(session => (
                <div key={session.session_id} className={`${styles.sessionItem} ${session.session_id === activeSessionId ? styles.sessionActive : ''}`}>
                  <button className={styles.sessionOpen} onClick={() => openSession(session.session_id)} disabled={streaming}>
                    <span className={styles.sessionTitle}>{session.title}</span>
                    <span className={styles.sessionMeta}>
                      {session.message_count} message{session.message_count === 1 ? '' : 's'}
                      {session.updated_at ? ` · ${new Date(session.updated_at).toLocaleDateString()}` : ''}
                    </span>
                  </button>
                  <button className={styles.sessionDelete} onClick={() => handleDeleteSession(session.session_id)} disabled={streaming} title="Delete conversation" aria-label="Delete conversation">
                    <Trash2 size={14} />
                  </button>
                </div>
              ))
            )}
          </div>

          <div className={styles.materialsList}>
            <h3 className={styles.materialsTitle}>
              <BookOpen size={16} />
              <span>Documents</span>
            </h3>
            {materials.length === 0 ? (
              <p className={styles.matEmpty}>No materials uploaded yet.</p>
            ) : (
              <>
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
                    <span className={styles.sourceName}>{mat.name}</span>
                    {mat.file_url && (
                      <button
                        type="button"
                        className={styles.sourceLink}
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
                  {group.topics.map(topic => (
                    <label key={topic.topic_name} className={styles.sourceItem}>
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
                      <span className={styles.sourceName}>{topic.topic_name}</span>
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

          <div className={styles.chatBody}>
            {loading ? (
              <div style={{ padding: 'var(--space-6)', display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
                <div style={{ height: 48, borderRadius: 'var(--radius-md)', background: 'var(--color-surface-container)', animation: 'pulse 1.5s infinite', width: '60%' }} />
                <div style={{ height: 48, borderRadius: 'var(--radius-md)', background: 'var(--color-surface-container)', animation: 'pulse 1.5s infinite', width: '40%' }} />
                <div style={{ height: 48, borderRadius: 'var(--radius-md)', background: 'var(--color-surface-container)', animation: 'pulse 1.5s infinite', width: '50%' }} />
              </div>
            ) : loadError ? (
              <div role="alert" style={{ padding: 'var(--space-6)', display: 'flex', flexDirection: 'column', gap: 'var(--space-3)', alignItems: 'flex-start' }}>
                <p className={styles.msgText}>{loadError}</p>
                <button className={styles.imageBtn} onClick={() => { setLoadError(null); setLoading(true); setReloadKey(k => k + 1); }}>
                  <RefreshCw size={16} /> Retry
                </button>
              </div>
            ) : (
              <>
                {historyError && activeSessionId && (
                  <div role="alert" style={{ padding: 'var(--space-4) var(--space-6)', display: 'flex', gap: 'var(--space-3)', alignItems: 'center', flexWrap: 'wrap' }}>
                    <p className={styles.msgText}>Couldn&apos;t load this conversation&apos;s history.</p>
                    <button className={styles.imageBtn} onClick={() => openSession(activeSessionId)}>
                      <RefreshCw size={16} /> Retry
                    </button>
                  </div>
                )}
                {messages.length === 0 ? (
                  !historyError && <p className={styles.msgText}>Ask a question about your course materials.</p>
                ) : (
              messages.map((msg, idx) => (
                <ChatMessage key={msg.id} msg={msg} feedbackLoading={feedbackLoading} onFeedback={handleFeedback}
                  onOpenSource={handleOpenSource} onCopy={handleCopy}
                  isStreaming={streaming && idx === messages.length - 1 && msg.role === 'assistant'}
                  onRegenerate={idx === messages.length - 1 && msg.role === 'assistant' && !streaming ? handleRegenerate : undefined}
                  onChip={idx === messages.length - 1 && msg.role === 'assistant' && !streaming ? handleChip : undefined} />
              ))
                )}
              </>
            )}
            <div ref={chatEndRef} />
          </div>

          <div className={styles.chatInputArea}>
            <div className={styles.bloomSelector}>
              <button className={styles.bloomToggle} onClick={() => setBloomOpen(!bloomOpen)}>
                {bloomLevel ? `L${bloomLevel}: ${BLOOM_LABELS[bloomLevel - 1]}` : 'Auto'}
                <ChevronDown size={14} />
              </button>
              {bloomOpen && (
                <div className={styles.bloomDropdown}>
                  <button className={styles.bloomOption} onClick={() => { setBloomLevel(null); setBloomOpen(false); }}>Auto (detect)</button>
                  {[1,2,3,4,5,6].map(l => (
                    <button key={l} className={styles.bloomOption} onClick={() => { setBloomLevel(l); setBloomOpen(false); }}>
                      L{l}: {BLOOM_LABELS[l - 1]}
                    </button>
                  ))}
                </div>
              )}
            </div>
            {selectedDocs.length === 0 && selectedTopics.length === 0 && (
              <p className={styles.noSourcesHint}>Select at least one document or topic from the sidebar to start chatting.</p>
            )}
            {imagePreviews.length > 0 && (
              <div className={styles.previewRow}>
                {imagePreviews.map(p => (
                  <div key={p.id} className={styles.previewChip}>
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img src={p.url} alt={p.name} className={styles.previewThumb} />
                    <button className={styles.previewRemove} onClick={() => removeImage(p.id)}><X size={14} /></button>
                  </div>
                ))}
              </div>
            )}
            <div className={styles.inputWrapper}>
              <textarea
                className={styles.chatInput}
                placeholder={selectedDocs.length === 0 && selectedTopics.length === 0 ? "Select sources above to start..." : "Ask about your course materials..."}
                value={inputValue}
                onChange={(e) => setInputValue(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); handleSend(); } }}
                rows={1}
                disabled={selectedDocs.length === 0 && selectedTopics.length === 0}
              />
              <input ref={fileInputRef} type="file" accept="image/jpeg,image/png" hidden onChange={handleImageSelect} />
              <button className={styles.imageBtn} onClick={() => fileInputRef.current?.click()} disabled={streaming || uploading || imageIds.length >= 5 || (selectedDocs.length === 0 && selectedTopics.length === 0)}>
                <ImageIcon size={18} />
              </button>
              <button
                className={`${styles.sendBtn} ${streaming ? styles.stopActive : (inputValue.trim() || imageIds.length > 0) ? styles.sendActive : ''}`}
                onClick={streaming ? handleStop : () => handleSend()}
                disabled={streaming ? false : (!inputValue.trim() && imageIds.length === 0) || (selectedDocs.length === 0 && selectedTopics.length === 0)}
                aria-label={streaming ? 'Stop generating' : 'Send message'}
              >
                {streaming ? <Square size={18} /> : <Send size={18} />}
              </button>
            </div>
            <p className={styles.disclaimer}>AI responses are generated from your uploaded course materials.</p>
          </div>
        </section>
      </div>
    </AppShell>
  );
}
