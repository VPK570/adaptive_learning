"use client";

import React, { useEffect } from 'react';
import { SquarePen, X } from 'lucide-react';
import { Notice } from '@/app/components/ui';
import type { Passage } from '@/lib/api/types';
import { ChatPane, useCourseChat } from '../CourseChat';
import chatStyles from '../CourseDetail.module.css';
import styles from './Reader.module.css';

/** The course's own chat beside the pages: the same conversations, in less room. */
export default function SideChat({ code, open, passage, onClearPassage, showSource, onClose }: {
  code: string;
  open: boolean;
  passage: Passage | null;
  onClearPassage: () => void;
  showSource: (path: string, page?: number) => boolean;
  onClose: () => void;
}) {
  const chat = useCourseChat(code, { showSource });
  const { streaming, stop, focusInput, loading } = chat;

  // Ready to type when the chat opens or a passage arrives.
  useEffect(() => { if (open && !loading) focusInput(); }, [open, loading, passage, focusInput]);

  return (
    <aside
      id="reader-chat"
      hidden={!open}
      className={`${chatStyles.chat} ${styles.chat}`}
      aria-label="Tutor"
      onKeyDown={e => {
        if (e.key !== 'Escape' || e.defaultPrevented) return;
        if (streaming) stop();
        else onClose();
      }}
    >
      <div className={styles.chatHead}>
        <h2>Tutor</h2>
        <button type="button" className={chatStyles.iconBtn} onClick={chat.startNew} disabled={streaming} aria-label="Start a new chat" title="New chat">
          <SquarePen size={19} aria-hidden="true" />
        </button>
        <button type="button" className={chatStyles.iconBtn} onClick={onClose} aria-label="Close the tutor" title="Close">
          <X size={20} aria-hidden="true" />
        </button>
      </div>
      {chat.loadError
        ? <Notice onRetry={chat.reload} className={styles.chatError}>{chat.loadError.message}</Notice>
        : <ChatPane chat={chat} passage={passage} onClearPassage={onClearPassage} />}
    </aside>
  );
}
