"use client";

import React, { use, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useQuery } from '@tanstack/react-query';
import { ChevronLeft, PanelLeft, SquarePen, X } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import { CourseIcon } from '@/app/components/CourseIcon';
import CurriculumView from '@/app/components/CurriculumView';
import Modal from '@/app/components/Modal';
import { useToast } from '@/app/components/ToastContext';
import { Button, ButtonLink, Mark } from '@/app/components/ui';
import { chatApi } from '@/lib/api/chat';
import { openAuthenticatedFile } from '@/lib/api/client';
import { coursesApi } from '@/lib/api/courses';
import { getErrorMessage } from '@/lib/errors';
import { markerFor } from '@/lib/markers';
import { rememberCourse, setUrlParams, studyPlanQuery, topicsQuery, useCourses } from '@/lib/queries';
import { usePageTitle } from '@/lib/usePageTitle';
import { useStudyTime } from '@/lib/useStudyTime';
import Composer from './Composer';
import MessageList from './MessageList';
import SessionList from './SessionList';
import { DocumentFilter, TopicFilter } from './SourceFilters';
import { narrowing } from './chatUtils';
import type { LoadError, TopicGroup } from './chatTypes';
import { useAnswerStream } from './useAnswerStream';
import { useChatSessions } from './useChatSessions';
import styles from './CourseDetail.module.css';

const LOAD_ERROR_TITLES: Record<LoadError['kind'], string> = {
  'not-found': 'Course not found',
  forbidden: 'No access to this course',
  other: 'Couldn’t load this course',
};

const count = (n: number, word: string) => (n ? `${n} ${word}${n === 1 ? '' : 's'}` : '');

export default function CourseDetailPage({ params }: { params: Promise<{ code: string }> }) {
  const { showToast } = useToast();
  const searchParams = useSearchParams();
  const { code } = use(params);
  const [bloomLevel, setBloomLevel] = useState<number | null>(null);
  const [selectedDocs, setSelectedDocs] = useState<string[]>(() => searchParams.getAll('doc'));
  const [selectedTopics, setSelectedTopics] = useState<string[]>(() => searchParams.getAll('topic'));
  // A question handed over by another page (?ask=), put in the box for the student to send.
  const [firstDraft] = useState(() => searchParams.get('ask') ?? '');
  const [feedbackLoading, setFeedbackLoading] = useState<Record<string | number, boolean>>({});
  const [panelOpen, setPanelOpen] = useState(false);
  const [showCurriculum, setShowCurriculum] = useState(false);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const busyRef = useRef(false);

  const chat = useChatSessions(code, busyRef);
  const { course, activeSessionId, loading, messages, setMessages, openSession, newSession, refreshSessions } = chat;

  const { data: structuredTopics = [] } = useQuery({ ...topicsQuery(code), enabled: !!course });

  // Approved curriculum only; drafts never reach students.
  const { data: curriculum } = useQuery({
    queryKey: ['curriculum', code],
    queryFn: () => coursesApi.getCurriculum(code),
    staleTime: 60_000,
    enabled: !!course,
  });

  // Topic checkboxes grouped by module (topics from before modules existed form one group).
  const topicGroups = useMemo(() => {
    const groups: TopicGroup[] = [];
    for (const t of structuredTopics) {
      const key = t.module_no != null ? String(t.module_no) : 'other';
      let g = groups.find(x => x.key === key);
      if (!g) {
        const title = curriculum?.modules.find(m => m.module_no === t.module_no)?.title;
        const label = t.module_no != null ? `${title ?? `Module ${t.module_no}`}` : '';
        g = { key, label, topics: [] };
        groups.push(g);
      }
      g.topics.push(t);
    }
    return groups;
  }, [structuredTopics, curriculum]);

  const materials = useMemo(() => course?.documents ?? [], [course]);

  // The ticked sources live in the URL, so a reload or a shared link keeps them.
  useEffect(() => { setUrlParams({ doc: selectedDocs, topic: selectedTopics, ask: null }); }, [selectedDocs, selectedTopics]);
  useEffect(() => { if (course) rememberCourse(code); }, [course, code]);
  // Ticks from an old link whose document or topic is gone would silently narrow the search.
  if (course && selectedDocs.some(d => !materials.some(m => m.name === d))) {
    setSelectedDocs(selectedDocs.filter(d => materials.some(m => m.name === d)));
  }
  if (structuredTopics.length && selectedTopics.some(t => !structuredTopics.some(s => s.topic_name === t))) {
    setSelectedTopics(selectedTopics.filter(t => structuredTopics.some(s => s.topic_name === t)));
  }

  const sourceTitles = useMemo(() => narrowing(selectedDocs, materials.length), [selectedDocs, materials]);
  const topics = useMemo(() => narrowing(selectedTopics, structuredTopics.length), [selectedTopics, structuredTopics]);
  const narrowed = sourceTitles.length + topics.length > 0;
  const scopeLabel = narrowed
    ? [count(sourceTitles.length, 'document'), count(topics.length, 'topic')].filter(Boolean).join(', ')
    : 'all your course notes';

  const { streaming, limitedUntil, announcement, ask, regenerate, stop } = useAnswerStream({
    code, sessionId: activeSessionId, bloomLevel, sourceTitles, topics, busyRef, messages, setMessages,
    bumpSession: chat.bumpSession, refreshSessions,
  });

  /** Back to the question box after a button that disappears; not on touch, where it opens the keyboard. */
  const focusInput = useCallback(() => {
    if (window.matchMedia('(pointer: fine)').matches) inputRef.current?.focus();
  }, []);

  const handleSend = useCallback((text: string, imageIds: string[], imageUrls: string[]) => {
    if (!text.trim() || busyRef.current || loading || !course || !activeSessionId) return false;
    ask(text, imageIds, imageUrls);
    focusInput();
    return true;
  }, [ask, loading, course, activeSessionId, focusInput]);

  const handleChip = useCallback((text: string) => { handleSend(text, [], []); }, [handleSend]);

  const handleRegenerate = useCallback(() => {
    void regenerate();
    focusInput();
  }, [regenerate, focusInput]);

  const handleEdit = useCallback((text: string) => {
    void regenerate(text);
    focusInput();
  }, [regenerate, focusInput]);

  const handleOpenSource = useCallback((path: string, page?: number) => {
    openAuthenticatedFile(path, page).catch((err) => showToast(getErrorMessage(err, 'Couldn’t open that document'), 'error'));
  }, [showToast]);

  const findDocument = useCallback(
    (title: string) => materials.find(d => d.name.toLowerCase() === title.toLowerCase())?.file_url,
    [materials],
  );

  const handleFeedback = useCallback(async (msgId: string | number, helpful: boolean) => {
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

  const handleOpenSession = useCallback((sessionId: string) => {
    setPanelOpen(false);
    if (sessionId !== activeSessionId) void openSession(sessionId);
  }, [activeSessionId, openSession]);

  const handleNewSession = useCallback(() => {
    setPanelOpen(false);
    void newSession();
    focusInput();
  }, [newSession, focusInput]);

  const { data: allCourses = [] } = useCourses();
  const map = chat.studentMap;
  const known = map?.overall_mastery ?? 0;
  const colour = markerFor(code, allCourses.map(c => c.course_code));

  usePageTitle(course?.course_name);
  useStudyTime(course && code, 'chat');

  /** The open conversation as a Markdown file: to print, or to keep with other notes. */
  const downloadConversation = () => {
    const title = chat.sessions.find(s => s.session_id === activeSessionId)?.title || 'Conversation';
    const body = messages.filter(m => m.text).map(m => {
      if (m.role === 'user') return `## ${m.text}`;
      const from = (m.sources ?? []).map(s => `${s.file || s.source_title}${s.page ? `, page ${s.page}` : ''}`);
      return m.text + (from.length ? `\n\nFrom: ${[...new Set(from)].join('; ')}` : '');
    });
    const url = URL.createObjectURL(new Blob([`# ${title}\n\n${course?.course_name ?? code}\n\n${body.join('\n\n')}\n`], { type: 'text/markdown' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `${title.replace(/[^\p{L}\p{N} _-]+/gu, '').trim().slice(0, 60) || 'conversation'}.md`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const { data: plan } = useQuery({ ...studyPlanQuery(code), enabled: !!course });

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

  if (chat.loadError) {
    return (
      <AppShell role="student" nav="home" back={{ href: '/student/dashboard', label: 'Home' }}>
        <div className={styles.loadError} role="alert">
          <h1>{LOAD_ERROR_TITLES[chat.loadError.kind]}</h1>
          <p>{chat.loadError.message}</p>
          <div>
            {chat.loadError.kind === 'other' && <Button variant="primary" onClick={chat.reload}>Try again</Button>}
            <ButtonLink href="/student/dashboard">See your courses</ButtonLink>
          </div>
        </div>
      </AppShell>
    );
  }

  return (
    <AppShell role="student" nav="home" fill>
      <div className={styles.layout}>
        <aside
          id="course-panel"
          aria-label="Conversations and sources"
          className={`${styles.panel} ${panelOpen ? styles.panelOpen : ''}`}
          onKeyDown={e => { if (e.key === 'Escape') setPanelOpen(false); }}
        >
          <div className={styles.panelTop}>
            <Link href="/student/dashboard" className={styles.back}><ChevronLeft size={18} aria-hidden="true" />Home</Link>
            <button type="button" className={`${styles.iconBtn} ${styles.panelClose}`} onClick={() => setPanelOpen(false)} aria-label="Close conversations and sources">
              <X size={20} aria-hidden="true" />
            </button>
          </div>
          <header>
            <h1 id="course-title" className={styles.courseTitle}>
              {course
                ? <>
                    <CourseIcon icon={course.icon} className={styles.courseIcon} />
                    <Mark key={map ? 'known' : 'wait'} value={known} colour={colour}>{course.course_name}</Mark>
                  </>
                : <span className={styles.waiting}>{code}</span>}
            </h1>
            {course?.owner_name && <p className={styles.known}>Taught by {course.owner_name}</p>}
            <p className={styles.known}>
              {map && (known > 0 ? `${Math.round(known * 100)}% known. ` : 'Not started. ')}
              <Link href={`/student/progress?course=${encodeURIComponent(code)}`}>See your progress</Link>
            </p>
          </header>
          <SessionList
            sessions={chat.sessions}
            activeId={activeSessionId}
            disabled={streaming}
            deleting={chat.deleting}
            loadFailed={chat.sessionsError}
            onRetry={refreshSessions}
            onOpen={handleOpenSession}
            onNew={handleNewSession}
            onDelete={chat.deleteSession}
            onDownload={messages.length > 0 && !streaming ? downloadConversation : undefined}
          />
          {course && <DocumentFilter materials={materials} selected={selectedDocs} onChange={setSelectedDocs} onOpen={handleOpenSource} />}
          <TopicFilter
            groups={topicGroups}
            selected={selectedTopics}
            onChange={setSelectedTopics}
            onViewCurriculum={curriculum?.has_curriculum ? () => setShowCurriculum(true) : undefined}
          />
        </aside>
        {panelOpen && <div className={styles.scrim} onClick={() => setPanelOpen(false)} aria-hidden="true" />}

        <Modal isOpen={showCurriculum} onClose={() => setShowCurriculum(false)} title="Syllabus">
          {curriculum && <CurriculumView curriculum={curriculum} />}
        </Modal>

        <section
          className={styles.chat}
          aria-label="Tutor"
          onKeyDown={e => {
            // Escape closes an open menu first (it prevents the default); otherwise it stops the answer.
            if (e.key === 'Escape' && streaming && !e.defaultPrevented) stop();
          }}
        >
          <div className={styles.chatTop}>
            <button
              type="button"
              className={styles.iconBtn}
              onClick={() => setPanelOpen(o => !o)}
              aria-expanded={panelOpen}
              aria-controls="course-panel"
              aria-label="Conversations and sources"
            >
              <PanelLeft size={20} aria-hidden="true" />
            </button>
            <p className={styles.chatTopTitle}>{course?.course_name || code}</p>
            <button type="button" className={styles.iconBtn} onClick={handleNewSession} disabled={streaming} aria-label="Start a new chat">
              <SquarePen size={19} aria-hidden="true" />
            </button>
          </div>
          <p className="sr-only" role="status">{announcement}</p>
          <MessageList
            sessionId={activeSessionId}
            messages={messages}
            loading={loading}
            historyError={chat.historyError}
            onRetryHistory={() => { if (activeSessionId) void openSession(activeSessionId); }}
            streaming={streaming}
            limitedUntil={limitedUntil}
            feedbackLoading={feedbackLoading}
            starters={starters}
            findDocument={findDocument}
            onFeedback={handleFeedback}
            onOpenSource={handleOpenSource}
            onRegenerate={handleRegenerate}
            onEdit={handleEdit}
            onChip={handleChip}
          />
          <Composer
            code={code}
            sessionId={activeSessionId}
            inputRef={inputRef}
            firstDraft={firstDraft}
            disabled={!course}
            loading={loading}
            streaming={streaming}
            limitedUntil={limitedUntil}
            bloomLevel={bloomLevel}
            onBloomChange={setBloomLevel}
            scopeLabel={scopeLabel}
            onClearScope={narrowed ? () => { setSelectedDocs([]); setSelectedTopics([]); } : undefined}
            onSend={handleSend}
            onStop={stop}
          />
        </section>
      </div>
    </AppShell>
  );
}
