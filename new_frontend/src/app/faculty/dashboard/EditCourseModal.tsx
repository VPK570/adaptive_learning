"use client";

import React, { useId, useRef, useState } from 'react';
import Modal from '@/app/components/Modal';
import { CourseIconPicker } from '@/app/components/CourseIcon';
import FormField from '@/app/components/FormField';
import { Button, Notice } from '@/app/components/ui';
import { coursesApi } from '@/lib/api/courses';
import type { Course } from '@/lib/api/types';
import { useToast } from '@/app/components/ToastContext';
import { getErrorMessage } from '@/lib/errors';
import fieldStyles from '@/app/components/FormField.module.css';
import styles from './Faculty.module.css';

// Limits mirror backend/app/schemas.py CourseUpdate.
const MAX_NAME = 100;
const MAX_DESCRIPTION = 500;

/** Edit a course's name, description and icon. Mount it only while open so it starts from `course`. */
export default function EditCourseModal({ course, onClose, onSaved }: {
  course: Pick<Course, 'course_code' | 'course_name' | 'description' | 'icon'>;
  onClose: () => void;
  onSaved: (updated: Course) => void;
}) {
  const { showToast } = useToast();
  const formId = useId();
  const nameId = useId();
  const descId = useId();
  const [courseName, setCourseName] = useState(course.course_name || '');
  const [description, setDescription] = useState(course.description || '');
  const [icon, setIcon] = useState(course.icon);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [touched, setTouched] = useState(false);
  const inFlight = useRef(false);

  const nameError = courseName.trim() ? '' : 'Enter a course name.';
  const descError = description.trim() ? '' : 'Enter a short description.';
  const showErr = (msg: string) => (touched && msg) || undefined;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (inFlight.current) return;
    setTouched(true);
    if (nameError || descError) {
      document.getElementById(nameError ? nameId : descId)?.focus();
      return;
    }
    inFlight.current = true;
    setSaving(true);
    setError('');
    try {
      const updated = await coursesApi.update(course.course_code, {
        course_name: courseName.trim(),
        description: description.trim(),
        icon,
      });
      showToast('Course saved', 'success');
      onSaved(updated);
      onClose();
    } catch (err) {
      setError(getErrorMessage(err, 'Couldn’t save the course. Try again.'));
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  };

  const footer = (
    <>
      <Button onClick={onClose} disabled={saving}>Cancel</Button>
      <Button type="submit" form={formId} variant="primary" busy={saving} disabled={saving}>Save</Button>
    </>
  );

  return (
    <Modal isOpen onClose={onClose} title={`Edit ${course.course_code}`} footer={footer} busy={saving}>
      <form id={formId} className={styles.modalForm} onSubmit={handleSubmit} noValidate>
        {error && <Notice>{error}</Notice>}
        <FormField
          id={nameId}
          label="Course name"
          value={courseName}
          onChange={e => setCourseName(e.target.value)}
          maxLength={MAX_NAME}
          required
          error={showErr(nameError)}
          hint="The course code can’t be changed."
        />
        <div>
          <label htmlFor={descId} className={fieldStyles.label}>Description</label>
          <textarea
            id={descId}
            value={description}
            onChange={e => setDescription(e.target.value)}
            rows={3}
            maxLength={MAX_DESCRIPTION}
            required
            aria-invalid={!!showErr(descError) || undefined}
            aria-describedby={`${descId}-hint`}
          />
          <span id={`${descId}-hint`} className={showErr(descError) ? fieldStyles.error : fieldStyles.hint}>
            {showErr(descError) || `${description.length} of ${MAX_DESCRIPTION} characters`}
          </span>
        </div>
        <CourseIconPicker value={icon} onChange={setIcon} />
      </form>
    </Modal>
  );
}
