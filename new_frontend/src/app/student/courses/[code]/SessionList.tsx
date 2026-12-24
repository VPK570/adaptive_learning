"use client";

import React, { useState } from 'react';
import { Download, SquarePen, Trash2 } from 'lucide-react';
import Modal from '@/app/components/Modal';
import { Button, Notice } from '@/app/components/ui';
import type { ChatSession } from '@/lib/api/types';
import { friendlyDate } from '@/lib/study';
import styles from './CourseDetail.module.css';

/** With fewer conversations than this, looking is quicker than typing. */
const SEARCH_FROM = 6;

export default function SessionList({ sessions, activeId, disabled, deleting, loadFailed, onRetry, onOpen, onNew, onDelete, onDownload }: {
  sessions: ChatSession[];
  activeId: string | null;
  /** An answer is being streamed: conversations can't be switched. */
  disabled: boolean;
  deleting: boolean;
  loadFailed: boolean;
  onRetry: () => void;
  onOpen: (sessionId: string) => void;
  onNew: () => void;
  onDelete: (sessionId: string) => Promise<boolean>;
  /** Saves the open conversation as a file; missing while there is nothing to save. */
  onDownload?: () => void;
}) {
  const [search, setSearch] = useState('');
  const [toDelete, setToDelete] = useState<ChatSession | null>(null);

  // A freshly created conversation has no messages yet, so the server doesn't list it.
  const visible: ChatSession[] = activeId && !sessions.some(s => s.session_id === activeId)
    ? [{ session_id: activeId, title: 'New chat', message_count: 0 }, ...sessions]
    : sessions;
  const searchable = visible.length >= SEARCH_FROM;
  const wanted = searchable ? search.trim().toLowerCase() : '';
  const shown = wanted ? visible.filter(s => s.title.toLowerCase().includes(wanted)) : visible;

  const confirmDelete = async () => {
    if (toDelete && await onDelete(toDelete.session_id)) setToDelete(null);
  };

  return (
    <section className={styles.block} aria-labelledby="chats-title">
      <div className={styles.blockHead}>
        <h2 id="chats-title" className={styles.blockTitle}>Conversations</h2>
        <Button size="sm" onClick={onNew} disabled={disabled}><SquarePen size={15} aria-hidden="true" />New chat</Button>
      </div>
      {loadFailed && <Notice onRetry={onRetry}>Couldn’t load your earlier conversations.</Notice>}
      {searchable && (
        <input
          type="search"
          className={styles.sessionSearch}
          value={search}
          onChange={e => setSearch(e.target.value)}
          placeholder="Search conversations"
          aria-label="Search conversations"
        />
      )}
      {wanted && shown.length === 0 && <p className={styles.noMatch} role="status">No conversation matches “{search.trim()}”.</p>}
      <ul className={styles.sessions}>
        {shown.map(session => {
          const active = session.session_id === activeId;
          return (
            <li key={session.session_id} className={active ? styles.sessionActive : undefined}>
              <button type="button" className={styles.sessionOpen} onClick={() => onOpen(session.session_id)} disabled={disabled}
                title={session.title} aria-label={session.message_count ? undefined : 'Unsent conversation'} aria-current={active ? 'true' : undefined}>
                <span className={styles.sessionTitle}>{session.title}</span>
                <span className={styles.sessionDate}>{friendlyDate(session.updated_at)}</span>
              </button>
              {active && onDownload && (
                <button type="button" className={styles.iconBtn} onClick={onDownload} title="Download" aria-label="Download this conversation">
                  <Download size={16} aria-hidden="true" />
                </button>
              )}
              {session.message_count > 0 && (
                <button type="button" className={styles.iconBtn} onClick={() => setToDelete(session)} disabled={disabled}
                  title="Delete" aria-label={`Delete conversation ${session.title}`}>
                  <Trash2 size={16} aria-hidden="true" />
                </button>
              )}
            </li>
          );
        })}
      </ul>

      <Modal
        isOpen={!!toDelete}
        onClose={() => setToDelete(null)}
        title="Delete conversation?"
        busy={deleting}
        footer={
          <>
            <Button onClick={() => setToDelete(null)} disabled={deleting}>Cancel</Button>
            <Button variant="danger" onClick={confirmDelete} busy={deleting} disabled={deleting}>Delete</Button>
          </>
        }
      >
        <p>&ldquo;{toDelete?.title}&rdquo; and its messages will be removed for good.</p>
      </Modal>
    </section>
  );
}
