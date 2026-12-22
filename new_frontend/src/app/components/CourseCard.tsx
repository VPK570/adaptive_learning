import React from 'react';
import Link from 'next/link';
import { FileText, ArrowRight, UploadCloud, BarChart2, Wand2, Pencil } from 'lucide-react';
import { DeleteIconButton } from './ConfirmDialog';
import styles from './CourseCard.module.css';

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

type FacultyCourse = {
  code: string;
  title: string;
  students?: number;
  docCount?: number;
};

type StudentCourse = {
  id: string;
  title: string;
  description?: string;
  docCount?: number;
  color?: string;
};

export default function CourseCard({ course, variant = 'student', onEdit, onDelete }: {
  course: FacultyCourse | StudentCourse;
  variant?: 'faculty' | 'student';
  /** Faculty only: show edit / delete buttons on the card. */
  onEdit?: () => void;
  onDelete?: () => void;
}) {
  if (variant === 'faculty') {
    const c = course as FacultyCourse;
    const code = encodeURIComponent(c.code);
    return (
      <div className={`${styles.card} ${styles.facultyCard} ${styles.clickable}`}>
        <div className={styles.header}>
          <div className={styles.headerText}>
            <span className={styles.code}>{c.code}</span>
            {/* Stretched link: makes the whole card open the course page. */}
            <h3 className={styles.title}>
              <Link href={`/faculty/course/${code}`} className={styles.stretchedLink}>
                {c.title}
              </Link>
            </h3>
            <p className={styles.meta}>
              {plural(c.students ?? 0, 'student', 'students')} • {plural(c.docCount ?? 0, 'document', 'documents')}
            </p>
          </div>
          {(onEdit || onDelete) && (
            <div className={styles.cardTools}>
              {onEdit && (
                <button type="button" className={styles.toolBtn} onClick={onEdit} aria-label={`Edit ${c.code}`} title="Edit course">
                  <Pencil size={16} aria-hidden="true" />
                </button>
              )}
              {onDelete && <DeleteIconButton label={`Delete ${c.code}`} onClick={onDelete} />}
            </div>
          )}
        </div>
        <div className={styles.actions}>
          <Link href={`/faculty/course/${code}`} className={styles.ghostBtn}>
            <UploadCloud size={16} />
            <span>Upload Materials</span>
          </Link>
          <Link href={`/faculty/generate?course=${code}`} className={styles.ghostBtn}>
            <Wand2 size={16} />
            <span>Generate Paper</span>
          </Link>
          <Link href={`/faculty/analytics?course=${code}`} className={styles.ghostBtn}>
            <BarChart2 size={16} />
            <span>View Analytics</span>
          </Link>
        </div>
      </div>
    );
  }

  // student variant
  const c = course as StudentCourse;
  return (
    <div className={`${styles.card} ${styles.clickable}`}>
      <div className={styles.studentHeader}>
        <div className={`${styles.dot} ${styles[c.color || ''] || styles.primary}`} />
        <h3 className={styles.title}>
          <Link href={`/student/courses/${encodeURIComponent(c.id)}`} className={styles.stretchedLink}>
            {c.title}
          </Link>
        </h3>
      </div>
      <p className={styles.description}>{c.description}</p>

      <div className={styles.footer}>
        <div className={styles.docCount}>
          <FileText size={16} className={styles.docIcon} />
          <span className={styles.docText}>{plural(c.docCount ?? 0, 'doc', 'docs')}</span>
        </div>
        <span className={styles.ghostBtn} aria-hidden="true">
          <span>Open</span>
          <ArrowRight size={16} />
        </span>
      </div>
    </div>
  );
}
