"use client";

import React, { useState } from 'react';
import Sidebar, { SIDEBAR_ID } from './Sidebar';
import TopBar from './TopBar';
import styles from './AppShell.module.css';
import { useAuthStore } from '@/lib/store/authStore';

function initialsOf(name: string): string {
  const parts = name.split(/[\s@._-]+/).filter(Boolean);
  return ((parts[0]?.[0] ?? 'U') + (parts[1]?.[0] ?? '')).toUpperCase();
}

export default function AppShell({ 
  children, 
  navRole = 'student', 
  activeNavKey = 'dashboard', 
  topBarVariant = 'search',
  user = undefined,
  tabs = undefined,
  activeTab = undefined,
  onTabChange = undefined,
  breadcrumbs = undefined,
  onBack = undefined
}: {
  children: React.ReactNode;
  navRole?: string;
  activeNavKey?: string;
  topBarVariant?: string;
  user?: { name: string; initials?: string; role?: string };
  tabs?: { key: string; label: string }[];
  activeTab?: string;
  onTabChange?: (key: string) => void;
  breadcrumbs?: { label: string; href?: string }[];
  onBack?: () => void;
}) {
  const [isMobileMenuOpen, setIsMobileMenuOpen] = useState(false);
  const storeUser = useAuthStore((s) => s.user);
  // An explicit user prop wins; otherwise show the signed-in user, never a placeholder identity.
  const activeUser = user?.name
    ? user
    : storeUser
      ? { name: storeUser.name || storeUser.email, initials: initialsOf(storeUser.name || storeUser.email), role: storeUser.role }
      : { name: 'User', initials: 'U' };

  return (
    <div className={styles.appContainer}>
      <Sidebar 
        navRole={navRole} 
        activeNavKey={activeNavKey} 
        isOpen={isMobileMenuOpen} 
        onClose={() => setIsMobileMenuOpen(false)} 
      />
      
      <div className={styles.mainContent}>
        <TopBar 
          variant={topBarVariant}
          onMenuClick={() => setIsMobileMenuOpen(true)}
          menuOpen={isMobileMenuOpen}
          menuControlsId={SIDEBAR_ID}
          user={activeUser}
          tabs={tabs}
          activeTab={activeTab}
          onTabChange={onTabChange}
          breadcrumbs={breadcrumbs}
          onBack={onBack}
        />
        <main className={styles.pageContent}>
          {children}
        </main>
      </div>
    </div>
  );
}
