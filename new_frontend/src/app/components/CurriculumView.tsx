"use client";
import React from 'react';
import type { CourseCurriculum } from '@/lib/api/types';
import styles from './CurriculumView.module.css';

/** Read-only view of an approved curriculum: modules (hours) -> topics, and course outcomes. */
export default function CurriculumView({ curriculum }: { curriculum: CourseCurriculum }) {
  const moduleTitle = (no: number) => curriculum.modules.find(m => m.module_no === no)?.title ?? `Module ${no}`;
  return (
    <div className={styles.wrap}>
      <div>
        <h4 className={styles.sectionTitle}>Modules</h4>
        <div className={styles.wrap}>
          {curriculum.modules.map(m => (
            <div key={m.module_no ?? 'ungrouped'} className={styles.module}>
              <div className={styles.moduleHead}>
                <span className={styles.moduleTitle}>
                  {m.module_no != null ? `Module ${m.module_no}: ` : ''}{m.title}
                </span>
                <span className={styles.meta}>
                  {m.hours != null ? `${m.hours} hours` : ''}
                  {!m.assessable ? ' · not assessed' : ''}
                </span>
              </div>
              {m.topics.length > 0 ? (
                <ul className={styles.topics}>
                  {m.topics.map(t => (
                    <li key={t.topic_name}>
                      {t.topic_name}
                      {t.subtopics?.length > 0 && <span className={styles.subtopics}> ({t.subtopics.join(', ')})</span>}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className={styles.muted}>No assessed topics.</p>
              )}
            </div>
          ))}
        </div>
      </div>
      {curriculum.outcomes.length > 0 && (
        <div>
          <h4 className={styles.sectionTitle}>Course outcomes</h4>
          {curriculum.outcomes.map(o => (
            <div key={o.co_no} className={styles.co}>
              <div className={styles.coText}><strong>CO{o.co_no}.</strong> {o.text}</div>
              <div className={styles.chips}>
                {o.module_nos.length === 0 && <span className={styles.muted}>Not mapped to a module</span>}
                {o.module_nos.map(n => (
                  <span key={`m${n}`} className={`${styles.chip} ${styles.chipModule}`} title={moduleTitle(n)}>Module {n}</span>
                ))}
                {o.topic_names.map(n => <span key={n} className={styles.chip}>{n}</span>)}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
