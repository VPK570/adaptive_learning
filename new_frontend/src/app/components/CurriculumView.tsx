import type { CourseCurriculum } from '@/lib/api/types';
import { Tag } from './ui';
import styles from './CurriculumView.module.css';

/** Read-only view of an approved curriculum: modules (hours) with their topics, then course outcomes. */
export default function CurriculumView({ curriculum }: { curriculum: CourseCurriculum }) {
  const moduleTitle = (no: number) => curriculum.modules.find(m => m.module_no === no)?.title ?? `Module ${no}`;
  return (
    <div className={styles.wrap}>
      <div>
        {curriculum.modules.map(m => (
          <div key={m.module_no ?? 'ungrouped'} className={styles.module}>
            <span className={styles.moduleNo}>{m.module_no}</span>
            <div>
              <span className={styles.moduleTitle}>{m.title}</span>{' '}
              <span className={styles.meta}>
                {[m.hours != null && `${m.hours} hours`, !m.assessable && 'not assessed'].filter(Boolean).join(', ')}
              </span>
              {m.topics.length > 0 ? (
                <ul className={styles.topics}>
                  {m.topics.map(t => (
                    <li key={t.topic_name}>
                      {t.topic_name}
                      {t.subtopics?.length > 0 && <span className={styles.subtopics}>: {t.subtopics.join(', ')}</span>}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className={styles.muted}>No assessed topics.</p>
              )}
            </div>
          </div>
        ))}
      </div>
      {curriculum.outcomes.length > 0 && (
        <div>
          <h3 className={styles.sectionTitle}>Course outcomes</h3>
          {curriculum.outcomes.map(o => (
            <div key={o.co_no} className={styles.module}>
              <span className={styles.moduleNo}>{o.co_no}</span>
              <div>
                <p className={styles.coText}>{o.text}</p>
                <div className={styles.chips}>
                  {o.module_nos.length === 0 && <span className={styles.muted}>Not linked to a module</span>}
                  {o.module_nos.map(n => <Tag key={n} title={moduleTitle(n)}>Module {n}</Tag>)}
                  {o.topic_names.map(n => <Tag key={n}>{n}</Tag>)}
                </div>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
