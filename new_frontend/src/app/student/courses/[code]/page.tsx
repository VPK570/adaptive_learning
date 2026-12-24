"use client";

import React, { use, useCallback, useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { useQuery } from '@tanstack/react-query';
import { ChevronLeft, PanelLeft, SquarePen, X } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import { CourseIcon } from '@/app/components/CourseIcon';
import CurriculumView from '@/app/components/CurriculumView';
import Modal from '@/app/components/Modal';
import { Button, ButtonLink, Mark } from '@/app/components/ui';
import { coursesApi } from '@/lib/api/courses';
import { markerFor } from '@/lib/markers';
import { readerHref, rememberCourse, roadmapHref, setUrlParams, useCourses } from '@/lib/queries';
import { usePageTitle } from '@/lib/usePageTitle';
import { useStudyTime } from '@/lib/useStudyTime';
import { ChatPane, useCourseChat } from './CourseChat';
import SessionList from './SessionList';
import { DocumentFilter, TopicFilter } from './SourceFilters';
import type { LoadError, TopicGroup } from './chatTypes';
import styles from './CourseDetail.module.css';

const LOAD_ERROR_TITLES: Record<LoadError['kind'], string> = {
  'not-found': 'Course not found',
  forbidden: 'No access to this course',
  other: 'Couldn’t load this course',
};

const count = (n: number, word: string) => (n ? `${n} ${word}${n === 1 ? '' : 's'}` : '');

export default function CourseDetailPage({ params }: { params: Promise<{ code: string }> }) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { code } = use(params);
  const [selectedDocs, setSelectedDocs] = useState<string[]>(() => searchParams.getAll('doc'));
  const [selectedTopics, setSelectedTopics] = useState<string[]>(() => searchParams.getAll('topic'));
  // A question handed over by another page (?ask=), put in the box for the student to send.
  const [firstDraft] = useState(() => searchParams.get('ask') ?? '');
  const [panelOpen, setPanelOpen] = useState(false);
  const [showCurriculum, setShowCurriculum] = useState(false);

  const chat = useCourseChat(code, { selectedDocs, selectedTopics });
  const { course, activeSessionId, messages, openSession, startNew, streaming, stop, structuredTopics, materials } = chat;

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

  const narrowed = chat.sourceTitles.length + chat.topics.length > 0;
  const scopeLabel = narrowed
    ? [count(chat.sourceTitles.length, 'document'), count(chat.topics.length, 'topic')].filter(Boolean).join(', ')
    : 'all your course notes';

  const handleOpenSession = useCallback((sessionId: string) => {
    setPanelOpen(false);
    if (sessionId !== activeSessionId) void openSession(sessionId);
  }, [activeSessionId, openSession]);

  const handleNewSession = useCallback(() => {
    setPanelOpen(false);
    startNew();
  }, [startNew]);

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
      if (m.role === 'user') {
        const quote = m.passage && `\n\n> ${m.passage.text.replace(/\n/g, '\n> ')}\n\n${m.passage.document}, page ${m.passage.page}`;
        return `## ${m.text}${quote ?? ''}`;
      }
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
            <p className={styles.known}><Link href={roadmapHref(code)}>Exam roadmap</Link></p>
          </header>
          <SessionList
            sessions={chat.sessions}
            activeId={activeSessionId}
            disabled={streaming}
            deleting={chat.deleting}
            loadFailed={chat.sessionsError}
            onRetry={chat.refreshSessions}
            onOpen={handleOpenSession}
            onNew={handleNewSession}
            onDelete={chat.deleteSession}
            onDownload={messages.length > 0 && !streaming ? downloadConversation : undefined}
          />
          {course && <DocumentFilter materials={materials} selected={selectedDocs} onChange={setSelectedDocs} onOpen={name => router.push(readerHref(code, name))} />}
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
          <ChatPane
            chat={chat}
            firstDraft={firstDraft}
            scopeLabel={scopeLabel}
            onClearScope={narrowed ? () => { setSelectedDocs([]); setSelectedTopics([]); } : undefined}
          />
        </section>
      </div>
    </AppShell>
  );
}
