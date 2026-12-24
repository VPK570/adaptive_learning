"use client";

import React, { useState } from 'react';
import { useRouter } from 'next/navigation';
import { useQueryClient } from '@tanstack/react-query';
import { Button } from '@/app/components/ui';
import type { Course } from '@/lib/api/types';
import EditCourseModal from '@/app/faculty/dashboard/EditCourseModal';
import DeleteCourseDialog from '@/app/faculty/dashboard/DeleteCourseDialog';
import styles from './UploadMaterials.module.css';

/** Edit / delete buttons for the course page head. */
export default function CourseHeaderActions({ course }: { course: Course }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);

  return (
    <>
      <Button onClick={() => setEditing(true)}>Edit course</Button>
      <Button variant="quiet" className={styles.delete} onClick={() => setDeleting(true)}>Delete course</Button>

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
    </>
  );
}
