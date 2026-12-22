"use client";

import React, { useState } from 'react';
import { useRouter } from 'next/navigation';
import { useQueryClient } from '@tanstack/react-query';
import { Pencil, Trash2 } from 'lucide-react';
import type { Course } from '@/lib/api/types';
import EditCourseModal from '@/app/faculty/dashboard/EditCourseModal';
import DeleteCourseDialog from '@/app/faculty/dashboard/DeleteCourseDialog';
import styles from './CourseHeaderActions.module.css';

/** Edit / delete buttons for the course page header. */
export default function CourseHeaderActions({ course }: { course: Course }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);

  return (
    <div className={styles.actions}>
      <span className={styles.courseName}>
        <span aria-hidden="true">{course.icon || '📚'}</span> {course.course_name}
      </span>
      <button type="button" className={styles.btn} onClick={() => setEditing(true)}>
        <Pencil size={14} aria-hidden="true" /> Edit course
      </button>
      <button type="button" className={`${styles.btn} ${styles.danger}`} onClick={() => setDeleting(true)}>
        <Trash2 size={14} aria-hidden="true" /> Delete course
      </button>

      {editing && (
        <EditCourseModal
          course={course}
          onClose={() => setEditing(false)}
          onSaved={updated => {
            queryClient.setQueryData<Course>(['course', course.course_code], old => (old ? { ...old, ...updated } : old));
            void queryClient.invalidateQueries({ queryKey: ['courses'] });
          }}
        />
      )}
      <DeleteCourseDialog
        course={deleting ? course : null}
        onClose={() => setDeleting(false)}
        onDeleted={code => {
          setDeleting(false);
          queryClient.removeQueries({ queryKey: ['course', code] });
          void queryClient.invalidateQueries({ queryKey: ['courses'] });
          router.replace('/faculty/dashboard');
        }}
      />
    </div>
  );
}
