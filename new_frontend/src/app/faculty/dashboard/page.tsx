"use client";

import React, { useState } from 'react';
import Link from 'next/link';
import AppShell from '@/app/components/AppShell';
import { CourseIcon } from '@/app/components/CourseIcon';
import { Button, ButtonLink, Empty, Loading, Notice, PageHead } from '@/app/components/ui';
import { markerFor, markerVar } from '@/lib/markers';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { coursesApi } from '@/lib/api/courses';
import type { Course } from '@/lib/api/types';
import AddCourseModal from './AddCourseModal';
import DeleteCourseDialog from './DeleteCourseDialog';
import EditCourseModal from './EditCourseModal';
import { Pencil, Plus, Trash2 } from 'lucide-react';
import styles from './Faculty.module.css';

export default function FacultyDashboard() {
  const [showAddModal, setShowAddModal] = useState(false);
  const [editing, setEditing] = useState<Course | null>(null);
  const [deleting, setDeleting] = useState<Course | null>(null);
  const queryClient = useQueryClient();

  const { data, isLoading, isFetching, refetch } = useQuery({
    queryKey: ['courses', 'faculty'],
    queryFn: ({ signal }) => coursesApi.list(signal),
    staleTime: 30_000,
  });

  const courses = data ?? [];
  // Only when there is nothing to show: a failed background refresh keeps the loaded courses.
  const loadFailed = !data && !isLoading;

  const codes = courses.map(c => c.course_code);

  return (
    <AppShell role="faculty" nav="home">
      <PageHead
        title="Your courses"
        actions={<Button variant="primary" onClick={() => setShowAddModal(true)}><Plus size={18} aria-hidden="true" />Add course</Button>}
      >
        Upload notes and the tutor answers from them.
      </PageHead>

      {isLoading ? (
        <Loading label="Loading your courses" lines={6} />
      ) : loadFailed ? (
        <Notice onRetry={() => refetch()} retrying={isFetching}>Couldn’t load your courses.</Notice>
      ) : courses.length === 0 ? (
        <Empty title="No courses yet">Add a course, then upload its syllabus and notes so students can start learning.</Empty>
      ) : (
        <ul className={styles.courses}>
          {courses.map(c => {
            const href = `/faculty/course/${encodeURIComponent(c.course_code)}`;
            const docs = c.doc_count ?? 0;
            return (
              <li key={c.course_code}>
                <div className={styles.courseText}>
                  <h2 className={styles.courseName}>
                    <Link href={href}>
                      <span className={styles.swatch} style={{ background: markerVar(markerFor(c.course_code, codes)) }}><CourseIcon icon={c.icon} /></span>
                      {c.course_name}
                    </Link>
                  </h2>
                  <p className={styles.code}>{c.course_code}</p>
                  {docs === 0 && <p className={styles.nudge}>No notes yet, so the tutor has nothing to answer from. <Link href={href}>Upload some</Link></p>}
                </div>
                <dl className={styles.numbers}>
                  <div><dd>{c.student_count ?? 0}</dd><dt>Students</dt></div>
                  <div><dd>{docs}</dd><dt>Documents</dt></div>
                  <div><dd>{(c.total_queries ?? 0).toLocaleString()}</dd><dt>Questions asked</dt></div>
                </dl>
                <div className={styles.links}>
                  <ButtonLink size="sm" href={href} aria-label={`Manage ${c.course_name}`}>Manage</ButtonLink>
                  <ButtonLink size="sm" variant="quiet" href={`/faculty/analytics?course=${encodeURIComponent(c.course_code)}`} aria-label={`Analytics for ${c.course_name}`}>Analytics</ButtonLink>
                  <button type="button" className={styles.iconBtn} onClick={() => setEditing(c)} aria-label={`Edit ${c.course_name}`} title="Edit">
                    <Pencil size={17} aria-hidden="true" />
                  </button>
                  <button type="button" className={styles.iconBtn} onClick={() => setDeleting(c)} aria-label={`Delete ${c.course_name}`} title="Delete">
                    <Trash2 size={17} aria-hidden="true" />
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      )}

      <AddCourseModal
        isOpen={showAddModal}
        onClose={() => setShowAddModal(false)}
        onSuccess={() => queryClient.invalidateQueries({ queryKey: ['courses'] })}
      />
      {editing && (
        <EditCourseModal
          course={editing}
          onClose={() => setEditing(null)}
          onSaved={() => queryClient.invalidateQueries({ queryKey: ['courses'] })}
        />
      )}
      <DeleteCourseDialog
        course={deleting}
        onClose={() => setDeleting(null)}
        onDeleted={code => {
          setDeleting(null);
          queryClient.setQueryData<Course[]>(['courses', 'faculty'], old => old?.filter(c => c.course_code !== code));
          void queryClient.invalidateQueries({ queryKey: ['courses'] });
        }}
      />
    </AppShell>
  );
}
