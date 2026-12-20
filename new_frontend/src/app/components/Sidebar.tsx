import React, { useState } from 'react';
import Link from 'next/link';
import { LayoutDashboard, ClipboardCheck, Layers, Activity, BarChart2, FolderKanban, LogOut, Trophy } from 'lucide-react';
import { useAuthStore } from '@/lib/store/authStore';
import { useCollabEnabled } from '@/lib/api/collab';
import Modal from './Modal';
import styles from './Sidebar.module.css';

export default function Sidebar({ navRole, activeNavKey, isOpen, onClose }) {
  const logout = useAuthStore(s => s.logout);
  const [confirmLogout, setConfirmLogout] = useState(false);
  const collabEnabled = useCollabEnabled();

  const navItems = [];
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

  return (
    <>
      {/* Mobile Backdrop */}
      {isOpen && <div className={styles.backdrop} onClick={onClose} aria-hidden="true" />}
      
      <aside className={`${styles.sidebar} ${isOpen ? styles.open : ''}`}>
        <div className={styles.brandBlock}>
          <div className={styles.logo}>
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
              <path d="M22 10v6M2 10l10-5 10 5-10 5z"/>
              <path d="M6 12v5c3 3 9 3 12 0v-5"/>
            </svg>
          </div>
          <span className={styles.brandName}>Vbook LM</span>
        </div>

        <nav className={styles.navMain}>
          <ul className={styles.navList}>
            {navItems.map((item) => {
              const isActive = activeNavKey === item.key;
              const Icon = item.icon;
              return (
                <li key={item.key} className={styles.navItem}>
                  <Link href={item.href} className={`${styles.navLink} ${isActive ? styles.active : ''}`}>
                    <Icon size={20} className={styles.navIcon} />
                    <span>{item.label}</span>
                  </Link>
                </li>
              );
            })}
          </ul>
        </nav>

        <div className={styles.footerBlock}>
          <ul className={styles.navList}>
            <li className={styles.navItem}>
              <button onClick={() => setConfirmLogout(true)} className={styles.logoutBtn}>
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
            <button className={styles.modalCancel} onClick={() => setConfirmLogout(false)}>Cancel</button>
            <button className={styles.modalConfirm} onClick={() => { setConfirmLogout(false); logout(); }}>Log out</button>
          </>
        }
      >
        <p className={styles.modalText}>Are you sure you want to log out?</p>
      </Modal>
    </>
  );
}
