"use client";

import React from 'react';
import { Menu, ArrowLeft, Sun, Moon } from 'lucide-react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import AvatarOrInitials from './AvatarOrInitials';
import Breadcrumbs from './Breadcrumbs';
import styles from './TopBar.module.css';
import { useTheme } from '../context/ThemeContext';

export default function TopBar({ 
  variant, 
  onMenuClick, 
  user,
  tabs = [], 
  activeTab = '',
  onTabChange,
  breadcrumbs = [],
  onBack,
  menuOpen = undefined,
  menuControlsId = undefined,
}: {
  variant?: string;
  onMenuClick?: () => void;
  user?: { name?: string; avatarUrl?: string; initials?: string } | null;
  tabs?: { key: string; label: string }[];
  activeTab?: string;
  onTabChange?: (key: string) => void;
  breadcrumbs?: { label: string; href?: string }[];
  onBack?: () => void;
  /** Whether the mobile navigation drawer is open (drives aria-expanded). */
  menuOpen?: boolean;
  menuControlsId?: string;
}) {
  const pathname = usePathname();
  const roleMatch = pathname ? pathname.match(/^\/(student|faculty|admin)/) : null;
  const role = roleMatch ? roleMatch[1] : 'student';
  const profileUrl = `/${role}/profile`;
  const { theme, toggleTheme } = useTheme();

  return (
    <header className={styles.topBar}>
      <div className={styles.leftSection}>
        <button
          type="button"
          className={styles.menuBtn}
          onClick={onMenuClick}
          aria-label="Open navigation menu"
          aria-expanded={menuOpen}
          aria-controls={menuControlsId}
        >
          <Menu size={24} aria-hidden="true" />
        </button>

        {variant === 'tabs' && tabs.length > 0 && (
          <div className={styles.tabNav} role="tablist" aria-label="Sections">
            {tabs.map(tab => (
              <button
                key={tab.key}
                type="button"
                role="tab"
                aria-selected={activeTab === tab.key}
                className={`${styles.tabBtn} ${activeTab === tab.key ? styles.activeTab : ''}`}
                onClick={() => onTabChange && onTabChange(tab.key)}
              >
                {tab.label}
              </button>
            ))}
          </div>
        )}

        {variant === 'breadcrumbBack' && (
          <div className={styles.breadcrumbBackWrapper}>
            {onBack && (
              <>
                <button type="button" className={styles.backBtn} onClick={onBack}>
                  <ArrowLeft size={18} aria-hidden="true" />
                  <span>Back</span>
                </button>
                <div className={styles.divider} aria-hidden="true"></div>
              </>
            )}
            {breadcrumbs.length > 0 && (
              <Breadcrumbs items={breadcrumbs} />
            )}
          </div>
        )}
      </div>

      <div className={styles.rightSection}>
        <button
          type="button"
          className={styles.iconBtn}
          onClick={toggleTheme}
          aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
        >
          {theme === 'dark' ? <Sun size={20} aria-hidden="true" /> : <Moon size={20} aria-hidden="true" />}
        </button>
        
        <div className={styles.avatarContainer}>
          <Link href={profileUrl} className={styles.profileLink} aria-label="View profile">
            <AvatarOrInitials 
              name={user?.name || 'User'} 
              avatarUrl={user?.avatarUrl} 
              initials={user?.initials}
            />
          </Link>
        </div>
      </div>
    </header>
  );
}
