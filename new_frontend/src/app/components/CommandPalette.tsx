"use client";

import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { useQueries, useQuery } from '@tanstack/react-query';
import { ArrowRight, BookOpen, ListChecks, LogOut, MessageCircleQuestion, Moon, Plus, Search, Sun, type LucideIcon } from 'lucide-react';
import { coursesApi } from '@/lib/api/courses';
import type { Course } from '@/lib/api/types';
import { courseHref, courseMapQuery, lastCourse, practiceHref } from '@/lib/queries';
import { useAuthStore } from '@/lib/store/authStore';
import { askHref } from '@/lib/study';
import { useTheme } from '../context/ThemeContext';
import type { Role } from './AppShell';
import styles from './CommandPalette.module.css';

type Item = { id: string; group: string; label: string; hint?: string; icon: LucideIcon; run: () => void };

const MAX_PER_GROUP = 8; // a student has up to eight pages
const TOPIC_COURSES = 8; // one request per course

/** Every typed word has to start a word of the label (or of the hint). */
function matches(item: Item, words: string[]): boolean {
  const text = ` ${item.label} ${item.hint ?? ''}`.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ');
  return words.every(w => text.includes(` ${w}`));
}

/**
 * Jump to a page, a course or a topic, or hand a question to the tutor, without leaving the keyboard.
 * Mounted only while it is open, so nothing is fetched before.
 */
export default function CommandPalette({ role, pages, onClose }: {
  role: Role;
  pages: { label: string; href: string; icon: LucideIcon }[];
  onClose: () => void;
}) {
  const router = useRouter();
  const { setChoice } = useTheme();
  const logout = useAuthStore(s => s.logout);
  const dialog = useRef<HTMLDialogElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const id = useId();
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);

  // The same cache entries as the pages themselves use.
  const { data: courses = [] } = useQuery({
    queryKey: role === 'faculty' ? ['courses', 'faculty'] : ['courses'],
    queryFn: ({ signal }): Promise<Course[]> => coursesApi.list(signal),
    staleTime: 30_000,
  });
  const maps = useQueries({
    queries: (role === 'student' ? courses.slice(0, TOPIC_COURSES) : []).map(c => courseMapQuery(c.course_code)),
    combine: results => results.map(r => r.data),
  });

  // showModal() keeps focus inside, closes on Escape and gives focus back afterwards.
  useEffect(() => {
    const el = dialog.current;
    if (el && !el.open) el.showModal();
  }, []);

  const typed = query.trim();
  const items = useMemo(() => {
    const go = (href: string) => () => router.push(href);
    const all: Item[] = [
      ...pages.map(p => ({ id: `page-${p.href}`, group: 'Pages', label: p.label, icon: p.icon, run: go(p.href) })),
      ...courses.map(c => ({
        id: `course-${c.course_code}`, group: 'Courses', label: c.course_name, hint: c.course_code, icon: BookOpen,
        run: go(role === 'student' ? courseHref(c.course_code)
          : role === 'faculty' ? `/faculty/course/${encodeURIComponent(c.course_code)}`
          : '/admin/dashboard?tab=courses'),
      })),
      ...maps.flatMap((map, i) => (map?.topics ?? []).map(t => ({
        id: `topic-${map!.course_code}-${t.topic_id}`, group: 'Practise a topic', label: t.topic_name, hint: courses[i]?.course_name,
        icon: ListChecks, run: go(practiceHref(map!.course_code, t.topic_name)),
      }))),
      ...(role === 'faculty' ? courses.map(c => ({
        id: `paper-${c.course_code}`, group: 'Actions', label: `Write a paper for ${c.course_name}`, icon: Plus,
        run: go(`/faculty/generate?course=${encodeURIComponent(c.course_code)}`),
      })) : []),
      { id: 'light', group: 'Actions', label: 'Use the light theme', icon: Sun, run: () => setChoice('light') },
      { id: 'dark', group: 'Actions', label: 'Use the dark theme', icon: Moon, run: () => setChoice('dark') },
      { id: 'out', group: 'Actions', label: 'Sign out', icon: LogOut, run: () => logout() },
    ];
    const words = typed.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').split(' ').filter(Boolean);
    const seen = new Map<string, number>();
    const found = all.filter(item => {
      // Topics only once something is typed: there can be dozens.
      if (!words.length && item.id.startsWith('topic-')) return false;
      if (!matches(item, words)) return false;
      const n = seen.get(item.group) ?? 0;
      seen.set(item.group, n + 1);
      return n < MAX_PER_GROUP;
    });
    // The course whose topic was typed, else the one used last.
    const topic = found.find(i => i.id.startsWith('topic-'));
    const course = role !== 'student' ? undefined
      : courses.find(c => topic?.hint === c.course_name) ?? courses.find(c => c.course_code === lastCourse()) ?? courses[0];
    if (course && typed.length > 2) {
      found.push({
        id: 'ask', group: 'Tutor', label: `Ask “${typed}”`, hint: course.course_name, icon: MessageCircleQuestion,
        run: go(askHref(course.course_code, typed)),
      });
    }
    return found;
  }, [pages, courses, maps, role, typed, router, setChoice, logout]);

  const at = Math.min(active, items.length - 1);
  const choose = (item?: Item) => {
    if (!item) return;
    onClose();
    item.run();
  };

  useEffect(() => {
    list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' });
  }, [at, items]);

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.nativeEvent.isComposing) return;
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (step && items.length) {
      e.preventDefault();
      setActive((at + step + items.length) % items.length);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      choose(items[at]);
    }
  };

  const groups = [...new Set(items.map(i => i.group))];

  return (
    <dialog
      ref={dialog}
      className={styles.dialog}
      aria-label="Go to"
      onClose={onClose}
      onClick={e => { if (e.target === e.currentTarget) onClose(); }}
    >
      <div className={styles.panel}>
        <div className={styles.search}>
          <Search size={20} aria-hidden="true" />
          <input
            autoFocus
            type="text"
            role="combobox"
            aria-expanded="true"
            aria-controls={`${id}-list`}
            aria-activedescendant={items[at] ? `${id}-${at}` : undefined}
            aria-label={role === 'student' ? 'Find a page, course or topic, or ask a question' : 'Find a page or course'}
            placeholder={role === 'student' ? 'Find a page or topic, or ask a question' : 'Find a page or course'}
            autoComplete="off"
            maxLength={300}
            value={query}
            onChange={e => { setQuery(e.target.value); setActive(0); }}
            onKeyDown={onKeyDown}
          />
        </div>
        <div ref={list} id={`${id}-list`} role="listbox" aria-label="Results" className={styles.results}>
          {groups.map(group => (
            <div key={group} role="group" aria-label={group}>
              <p className={styles.group} aria-hidden="true">{group}</p>
              {items.map((item, i) => item.group === group && (
                <div
                  key={item.id}
                  id={`${id}-${i}`}
                  role="option"
                  aria-selected={i === at}
                  className={styles.item}
                  onMouseMove={() => { if (i !== at) setActive(i); }}
                  onClick={() => choose(item)}
                >
                  <item.icon size={18} aria-hidden="true" />
                  <span className={styles.label}>{item.label}</span>
                  {item.hint && <span className={styles.hint}>{item.hint}</span>}
                  <ArrowRight size={16} aria-hidden="true" className={styles.arrow} />
                </div>
              ))}
            </div>
          ))}
          {items.length === 0 && <p className={styles.none} role="status">Nothing matches “{typed}”.</p>}
        </div>
        <p className={styles.keys} aria-hidden="true"><kbd>↑</kbd><kbd>↓</kbd> to move, <kbd>Enter</kbd> to open, <kbd>Esc</kbd> to close</p>
      </div>
    </dialog>
  );
}
