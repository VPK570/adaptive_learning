"use client";

import React, { useEffect, useState } from 'react';
import Link from 'next/link';
import {
  BarChart2, ChevronLeft, FileText, FolderKanban, House, KeyRound, Layers, Library, ListChecks, LogOut, Medal,
  Highlighter, NotebookPen, Search, UserRound, Users, type LucideIcon,
} from 'lucide-react';
import AvatarOrInitials from './AvatarOrInitials';
import CommandPalette from './CommandPalette';
import Logo from './Logo';
import ThemePicker from './ThemePicker';
import { useAuthStore } from '@/lib/store/authStore';
import { useCollabEnabled } from '@/lib/api/collab';
import { useOnline } from '@/lib/useOnline';
import styles from './AppShell.module.css';

export type Role = 'student' | 'faculty' | 'admin';
type NavItem = { key: string; label: string; /** For the narrow tab bar on phones. */ short?: string; icon: LucideIcon; href: string };

const NAV: Record<Role, NavItem[]> = {
  student: [
    { key: 'home', label: 'Home', icon: House, href: '/student/dashboard' },
    { key: 'quiz', label: 'Quiz', icon: ListChecks, href: '/student/quiz' },
    { key: 'flashcards', label: 'Flashcards', short: 'Cards', icon: Layers, href: '/student/flashcards' },
    { key: 'revision', label: 'Revision', icon: NotebookPen, href: '/student/revision' },
    { key: 'progress', label: 'Progress', icon: Highlighter, href: '/student/progress' },
    { key: 'rewards', label: 'Rewards', icon: Medal, href: '/student/rewards' },
  ],
  faculty: [
    { key: 'home', label: 'Courses', icon: Library, href: '/faculty/dashboard' },
    { key: 'generate', label: 'Question papers', short: 'Papers', icon: FileText, href: '/faculty/generate' },
    { key: 'analytics', label: 'Analytics', icon: BarChart2, href: '/faculty/analytics' },
  ],
  admin: [
    { key: 'overview', label: 'Overview', icon: House, href: '/admin/dashboard' },
    { key: 'users', label: 'People', icon: Users, href: '/admin/dashboard?tab=users' },
    { key: 'courses', label: 'Courses', icon: Library, href: '/admin/dashboard?tab=courses' },
    { key: 'lockouts', label: 'Lockouts', icon: KeyRound, href: '/admin/dashboard?tab=lockouts' },
  ],
};

/**
 * The board with a sheet of paper on it. Navigation sits on the board as index tabs: down the side on a
 * computer, along the bottom on a phone.
 */
export default function AppShell({ children, role, nav, back, fill = false }: {
  children: React.ReactNode;
  role: Role;
  /** Key of the navigation item this page belongs to; '' for none. */
  nav: string;
  back?: { href: string; label: string };
  /** The page manages its own height and scrolling (the chat). Hides the phone's tab bar. */
  fill?: boolean;
}) {
  const user = useAuthStore(s => s.user);
  const logout = useAuthStore(s => s.logout);
  const collabEnabled = useCollabEnabled();
  const items = collabEnabled && role !== 'admin'
    ? [...NAV[role], { key: 'projects', label: 'Projects', icon: FolderKanban, href: `/${role}/projects` }]
    : NAV[role];
  const name = user?.name || user?.email || 'You';
  const profileHref = `/${role}/profile`;
  const online = useOnline();
  const [finding, setFinding] = useState(false);

  // Ctrl+K (or ⌘K) from anywhere, except over an open dialog.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key.toLowerCase() !== 'k' || !(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey) return;
      e.preventDefault();
      if (!document.querySelector('[role="dialog"]')) setFinding(open => !open);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  return (
    <div className={`${styles.board} ${fill ? styles.fill : ''}`}>
      <a href="#main-content" className={styles.skip}>Skip to main content</a>

      <div className={styles.side}>
        <Link href={items[0].href} className={styles.brand}>
          <Logo size={30} />
          <span>Vbook LM</span>
        </Link>

        <button type="button" className={styles.find} onClick={() => setFinding(true)} aria-haspopup="dialog" aria-keyshortcuts="Control+K Meta+K">
          <Search size={18} aria-hidden="true" />
          <span>Go to…</span>
          <kbd aria-hidden="true">Ctrl K</kbd>
        </button>

        <nav className={styles.nav} aria-label="Primary">
          <ul className={styles.navList}>
            {items.map(({ key, label, short, icon: Icon, href }) => (
              <li key={key}>
                <Link href={href} className={styles.tab} aria-current={key === nav ? 'page' : undefined}>
                  <Icon size={20} aria-hidden="true" />
                  <span className={short ? styles.long : undefined}>{label}</span>
                  {short && <span className={styles.short} aria-hidden="true">{short}</span>}
                </Link>
              </li>
            ))}
          </ul>
        </nav>

        <div className={styles.foot}>
          <ThemePicker />
          <Link href={profileHref} className={styles.me} aria-current={nav === 'profile' ? 'page' : undefined}>
            <AvatarOrInitials name={name} />
            <span className={styles.meText}>
              <span className={styles.meName}>{name}</span>
              <span className={styles.meHint}>Profile</span>
            </span>
          </Link>
          <button type="button" className={styles.signOut} onClick={() => logout()}>
            <LogOut size={18} aria-hidden="true" />
            Sign out
          </button>
        </div>
      </div>

      <main id="main-content" tabIndex={-1} className={styles.sheet}>
        <div className={styles.page}>
          {back && (
            <Link href={back.href} className={styles.back}>
              <ChevronLeft size={18} aria-hidden="true" />
              {back.label}
            </Link>
          )}
          {!online && !fill && (
            <p className={styles.offline} role="status">You’re offline. What’s on screen may be out of date, and nothing new is saved until you reconnect.</p>
          )}
          {children}
        </div>
      </main>

      {finding && (
        <CommandPalette
          role={role}
          pages={[...items, { label: 'Profile', href: profileHref, icon: UserRound }]}
          onClose={() => setFinding(false)}
        />
      )}
    </div>
  );
}
