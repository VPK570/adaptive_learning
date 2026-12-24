"use client";

import React from 'react';
import { BookOpen, ChevronDown } from 'lucide-react';
import { Button } from '@/app/components/ui';
import { narrowing } from './chatUtils';
import type { Material, TopicGroup } from './chatTypes';
import styles from './CourseDetail.module.css';

/** The backend searches at most this many documents / topics per question (routers/query.py). */
const MAX_FILTERS = 20;

function FilterRow({ name, checked, onChange, children }: {
  name: string;
  checked: boolean;
  onChange: () => void;
  children?: React.ReactNode;
}) {
  return (
    <div className={styles.source}>
      <label className={styles.sourceLabel}>
        <input type="checkbox" checked={checked} onChange={onChange} />
        <span className={styles.sourceName} title={name}>{name}</span>
      </label>
      {children}
    </div>
  );
}

function SelectAllRow({ all, selected, onChange }: { all: string[]; selected: string[]; onChange: (next: string[]) => void }) {
  const allOn = all.length > 0 && selected.length === all.length;
  return (
    <label className={`${styles.source} ${styles.sourceLabel}`}>
      <input
        type="checkbox"
       
        checked={allOn}
        ref={el => { if (el) el.indeterminate = !allOn && selected.length > 0; }}
        onChange={() => onChange(allOn ? [] : all)}
      />
      <span>Select all</span>
    </label>
  );
}

function LimitHint({ selected, total, noun }: { selected: string[]; total: number; noun: string }) {
  if (narrowing(selected, total).length <= MAX_FILTERS) return null;
  return <p className={styles.hint} role="status">Only the first {MAX_FILTERS} ticked {noun} are searched.</p>;
}

/** A section of the panel that folds away and says how much of it is ticked. */
function FilterBlock({ title, count, startOpen = false, children }: {
  title: string;
  count: number;
  startOpen?: boolean;
  children: React.ReactNode;
}) {
  return (
    <details className={styles.block} open={startOpen || count > 0 || undefined}>
      <summary>
        <h2 className={styles.blockTitle}>{title}</h2>
        {count > 0 && <span className={styles.hint}>{count} ticked</span>}
        <ChevronDown size={18} aria-hidden="true" />
      </summary>
      {children}
    </details>
  );
}

const toggled = (list: string[], name: string) => (list.includes(name) ? list.filter(n => n !== name) : [...list, name]);

export function DocumentFilter({ materials, selected, onChange, onOpen }: {
  materials: Material[];
  selected: string[];
  onChange: (next: string[]) => void;
  /** Opens a document in the reader. */
  onOpen: (name: string) => void;
}) {
  return (
    <FilterBlock title="Course notes" count={narrowing(selected, materials.length).length} startOpen>
      {materials.length === 0 ? (
        <p className={styles.hint}>No notes uploaded yet.</p>
      ) : (
        <>
          <p className={styles.hint}>Tick some to have the tutor answer from only those.</p>
          <SelectAllRow all={materials.map(m => m.name)} selected={selected} onChange={onChange} />
          <LimitHint selected={selected} total={materials.length} noun="documents" />
          {materials.map(({ name, file_url: path }) => (
            <FilterRow key={name} name={name} checked={selected.includes(name)} onChange={() => onChange(toggled(selected, name))}>
              {path && (
                <button type="button" className={styles.iconBtn} aria-label={`Read ${name}`} title="Read" onClick={() => onOpen(name)}>
                  <BookOpen size={17} aria-hidden="true" />
                </button>
              )}
            </FilterRow>
          ))}
        </>
      )}
    </FilterBlock>
  );
}

export function TopicFilter({ groups, selected, onChange, onViewCurriculum }: {
  groups: TopicGroup[];
  selected: string[];
  onChange: (next: string[]) => void;
  /** Given when the course has an approved curriculum. */
  onViewCurriculum?: () => void;
}) {
  const all = groups.flatMap(g => g.topics.map(t => t.topic_name));
  if (all.length === 0) return null;
  return (
    <FilterBlock title="Topics" count={narrowing(selected, all.length).length}>
      {onViewCurriculum && <Button size="sm" variant="quiet" onClick={onViewCurriculum}>See the full syllabus</Button>}
      <SelectAllRow all={all} selected={selected} onChange={onChange} />
      <LimitHint selected={selected} total={all.length} noun="topics" />
      {groups.map(group => (
        <React.Fragment key={group.key}>
          {group.label && <p className={styles.moduleLabel}>{group.label}</p>}
          {group.topics.map((topic, i) => (
            <FilterRow
              key={`${i}-${topic.topic_name}`}
              name={topic.topic_name}
              checked={selected.includes(topic.topic_name)}
              onChange={() => onChange(toggled(selected, topic.topic_name))}
            />
          ))}
        </React.Fragment>
      ))}
    </FilterBlock>
  );
}
