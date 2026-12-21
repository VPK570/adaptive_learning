"use client";

import React, { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { LayoutDashboard, ClipboardCheck, Layers, Activity, BarChart2, LogOut, Trophy, FileText, UserRound, FolderKanban } from 'lucide-react';
import { useAuthStore } from '@/lib/store/authStore';
import { useCollabEnabled } from '@/lib/api/collab';
import Modal from './Modal';
import styles from './Sidebar.module.css';

type NavItem = { key: string; label: string; icon: React.ComponentType<{ size?: number; className?: string }>; href: string };

/** Keys some pages pass that are not nav items themselves; map them onto the item they belong under. */
const NAV_KEY_ALIASES: Record<string, string> = {
  courses: 'dashboard',
  course: 'dashboard',
};

const MOBILE_QUERY = '(max-width: 1024px)';

function subscribeMobile(cb: () => void) {
  const mql = window.matchMedia(MOBILE_QUERY);
  mql.addEventListener('change', cb);
  return () => mql.removeEventListener('change', cb);
}
const getMobile = () => window.matchMedia(MOBILE_QUERY).matches;
const getMobileServer = () => false;

export const SIDEBAR_ID = 'app-sidebar';

export default function Sidebar({ navRole, activeNavKey, isOpen, onClose }: {
  navRole?: string;
  activeNavKey?: string;
  isOpen: boolean;
  onClose: () => void;
}) {
  const logout = useAuthStore(s => s.logout);
  const [confirmLogout, setConfirmLogout] = useState(false);
  const collabEnabled = useCollabEnabled();
  const pathname = usePathname() || '';
  const isMobile = useSyncExternalStore(subscribeMobile, getMobile, getMobileServer);
  const asideRef = useRef<HTMLElement>(null);
  const returnFocusRef = useRef<HTMLElement | null>(null);
  // AppShell passes a new onClose each render; keep the latest in a ref so the drawer effect doesn't re-run.
  const onCloseRef = useRef(onClose);
  useEffect(() => { onCloseRef.current = onClose; }, [onClose]);

  const navItems: NavItem[] = [];
  if (navRole === 'student') {
    navItems.push(
      { key: 'dashboard', label: 'Dashboard', icon: LayoutDashboard, href: '/student/dashboard' },
      { key: 'quiz', label: 'AI Quiz', icon: ClipboardCheck, href: '/student/quiz' },
      { key: 'flashcards', label: 'Flashcards', icon: Layers, href: '/student/flashcards' },
      { key: 'progress', label: 'Progress', icon: Activity, href: '/student/progress' },
      { key: 'rewards', label: 'Rewards', icon: Trophy, href: '/student/rewards' },
    );
  } else if (navRole === 'faculty') {
    navItems.push(
      { key: 'dashboard', label: 'Dashboard', icon: LayoutDashboard, href: '/faculty/dashboard' },
      { key: 'generate', label: 'Question Papers', icon: FileText, href: '/faculty/generate' },
      { key: 'analytics', label: 'Analytics', icon: BarChart2, href: '/faculty/analytics' },
    );
  } else if (navRole === 'admin') {
    navItems.push(
      { key: 'dashboard', label: 'Dashboard', icon: LayoutDashboard, href: '/admin/dashboard' },
    );
  }
  if (collabEnabled && (navRole === 'student' || navRole === 'faculty')) {
    navItems.push({ key: 'projects', label: 'Projects', icon: FolderKanban, href: `/${navRole}/projects` });
  }
  const roleSegment = navRole === 'faculty' || navRole === 'admin' ? navRole : 'student';
  const profileItem: NavItem = { key: 'profile', label: 'Profile', icon: UserRound, href: `/${roleSegment}/profile` };

  const allItems = [...navItems, profileItem];
  const requestedKey = activeNavKey ? (NAV_KEY_ALIASES[activeNavKey] ?? activeNavKey) : '';
  const activeKey = allItems.some(i => i.key === requestedKey)
    ? requestedKey
    : allItems.find(i => pathname === i.href || pathname.startsWith(`${i.href}/`))?.key ?? '';

  const drawerHidden = isMobile && !isOpen;

  // Mobile drawer: Escape closes, focus moves in on open and back out on close, body scroll is locked.
  useEffect(() => {
    if (!isMobile || !isOpen) return;
    returnFocusRef.current = document.activeElement as HTMLElement | null;
    const first = asideRef.current?.querySelector<HTMLElement>('a, button');
    first?.focus();

    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onCloseRef.current();
    };
    document.addEventListener('keydown', onKey);
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.removeEventListener('keydown', onKey);
      document.body.style.overflow = prevOverflow;
      returnFocusRef.current?.focus?.();
      returnFocusRef.current = null;
    };
  }, [isMobile, isOpen]);

  const closeOnMobile = () => { if (isMobile && isOpen) onClose(); };

  const renderLink = (item: NavItem) => {
    const isActive = activeKey === item.key;
    const Icon = item.icon;
    return (
      <li key={item.key} className={styles.navItem}>
        <Link
          href={item.href}
          className={`${styles.navLink} ${isActive ? styles.active : ''}`}
          aria-current={isActive ? 'page' : undefined}
          onClick={closeOnMobile}
        >
          <Icon size={20} className={styles.navIcon} />
          <span>{item.label}</span>
        </Link>
      </li>
    );
  };

  return (
    <>
      {/* Mobile Backdrop */}
      {isOpen && <div className={styles.backdrop} onClick={onClose} aria-hidden="true" />}

      <aside
        id={SIDEBAR_ID}
        ref={asideRef}
        className={`${styles.sidebar} ${isOpen ? styles.open : ''}`}
        aria-label="Main navigation"
        inert={drawerHidden}
      >
        <div className={styles.brandBlock}>
          <Link href={navItems[0]?.href || '/'} className={styles.brandLink} onClick={closeOnMobile}>
            <div className={styles.logo}>
              <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M22 10v6M2 10l10-5 10 5-10 5z"/>
                <path d="M6 12v5c3 3 9 3 12 0v-5"/>
              </svg>
            </div>
            <span className={styles.brandName}>Vbook LM</span>
          </Link>
        </div>

        <nav className={styles.navMain} aria-label="Primary">
          <ul className={styles.navList}>
            {navItems.map(renderLink)}
          </ul>
        </nav>

        <div className={styles.footerBlock}>
          <ul className={styles.navList}>
            {renderLink(profileItem)}
            <li className={styles.navItem}>
              <button type="button" onClick={() => setConfirmLogout(true)} className={styles.logoutBtn}>
                <LogOut size={20} className={styles.navIcon} />
                <span>Logout</span>
              </button>
            </li>
          </ul>
        </div>
      </aside>

      <Modal
        isOpen={confirmLogout}
        onClose={() => setConfirmLogout(false)}
        title="Log out"
        footer={
          <>
            <button type="button" className={styles.modalCancel} onClick={() => setConfirmLogout(false)}>Cancel</button>
            <button type="button" className={styles.modalConfirm} onClick={() => { setConfirmLogout(false); logout(); }}>Log out</button>
          </>
        }
      >
        <p className={styles.modalText}>Are you sure you want to log out?</p>
      </Modal>
    </>
  );
}
