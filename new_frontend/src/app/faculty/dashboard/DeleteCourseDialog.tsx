"use client";

import React, { useState } from 'react';
import ConfirmDialog from '@/app/components/ConfirmDialog';
import { coursesApi } from '@/lib/api/courses';
import { useToast } from '@/app/components/ToastContext';
import { getErrorMessage } from '@/lib/errors';

/**
 * Delete a course after the user types its code. Lists what goes with it: backend
 * app/courses.py delete_course removes every COURSE_SCOPED_TABLES row for the course.
 */
export default function DeleteCourseDialog({ course, onClose, onDeleted }: {
  course: { course_code: string; course_name?: string } | null;
  onClose: () => void;
  onDeleted: (code: string) => void;
}) {
  const { showToast } = useToast();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const close = () => {
    if (busy) return;
    setError('');
    onClose();
  };

  const confirm = async () => {
    if (!course || busy) return;
    setBusy(true);
    setError('');
    try {
      await coursesApi.remove(course.course_code);
      showToast(`${course.course_code} deleted`, 'success');
      onDeleted(course.course_code);
    } catch (err) {
      setError(getErrorMessage(err, 'Couldn’t delete the course. Try again.'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <ConfirmDialog
      isOpen={!!course}
      onClose={close}
      onConfirm={() => void confirm()}
      title={`Delete ${course?.course_code ?? 'course'}?`}
      confirmLabel="Delete course"
      busy={busy}
      error={error}
      confirmText={course?.course_code}
    >
      <p>
        This permanently deletes <strong>{course?.course_name || course?.course_code}</strong> and everything in it:
      </p>
      <ul>
        <li>Its notes, and everything the tutor learned from them</li>
        <li>The syllabus: modules, topics, course outcomes and drafts</li>
        <li>Student chats, saved quizzes and flashcard decks</li>
        <li>Student progress, rewards and projects for this course</li>
        <li>All enrolments, so students lose access</li>
      </ul>
      <p>This can&apos;t be undone.</p>
    </ConfirmDialog>
  );
}
