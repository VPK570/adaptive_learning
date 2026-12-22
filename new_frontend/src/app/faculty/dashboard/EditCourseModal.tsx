"use client";

import React, { useId, useRef, useState } from 'react';
import Modal from '@/app/components/Modal';
import { coursesApi } from '@/lib/api/courses';
import type { Course } from '@/lib/api/types';
import { useToast } from '@/app/components/ToastContext';
import { getErrorMessage } from '@/lib/errors';
import fieldStyles from '@/app/components/FormField.module.css';
import styles from './Faculty.module.css';

// Limits mirror backend/app/schemas.py CourseUpdate.
const MAX_NAME = 100;
const MAX_DESCRIPTION = 500;
const MAX_ICON = 10;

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
  const iconId = useId();
  const [courseName, setCourseName] = useState(course.course_name || '');
  const [description, setDescription] = useState(course.description || '');
  const [icon, setIcon] = useState(course.icon || '');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [touched, setTouched] = useState(false);
  const inFlight = useRef(false);

  const nameError = courseName.trim() ? '' : 'Course name is required.';
  const descError = description.trim() ? '' : 'Description is required.';
  const showErr = (msg: string) => touched && msg;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (inFlight.current) return;
    setTouched(true);
    if (nameError || descError) return;
    inFlight.current = true;
    setSaving(true);
    setError('');
    try {
      const updated = await coursesApi.update(course.course_code, {
        course_name: courseName.trim(),
        description: description.trim(),
        icon: icon.trim() || '📚',
      });
      showToast('Course updated.', 'success');
      onSaved(updated);
      onClose();
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to update the course. Please try again.'));
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  };

  const footer = (
    <>
      <button type="button" className={styles.secondaryBtn} onClick={onClose} disabled={saving}>
        Cancel
      </button>
      <button type="submit" form={formId} className={styles.addBtn} disabled={saving} aria-busy={saving}>
        {saving ? 'Saving...' : 'Save Changes'}
      </button>
    </>
  );

  return (
    <Modal isOpen onClose={onClose} title={`Edit ${course.course_code}`} footer={footer} busy={saving}>
      <form id={formId} className={styles.modalForm} onSubmit={handleSubmit} noValidate>
        {error && <p className={styles.formError} role="alert">{error}</p>}

        <div className={fieldStyles.fieldWrapper}>
          <label htmlFor={nameId} className={fieldStyles.label}>Course Name *</label>
          <input
            id={nameId}
            className={fieldStyles.input}
            value={courseName}
            onChange={e => setCourseName(e.target.value)}
            maxLength={MAX_NAME}
            aria-invalid={!!showErr(nameError) || undefined}
          />
          {showErr(nameError) && <span className={styles.fieldError}>{nameError}</span>}
        </div>

        <div className={fieldStyles.fieldWrapper}>
          <label htmlFor={descId} className={fieldStyles.label}>Description *</label>
          <textarea
            id={descId}
            className={styles.textarea}
            value={description}
            onChange={e => setDescription(e.target.value)}
            rows={3}
            maxLength={MAX_DESCRIPTION}
            aria-invalid={!!showErr(descError) || undefined}
            aria-describedby={`${descId}-hint`}
          />
          <span id={`${descId}-hint`} className={showErr(descError) ? styles.fieldError : styles.fieldHint}>
            {showErr(descError) || `${description.length} / ${MAX_DESCRIPTION}`}
          </span>
        </div>

        <div className={fieldStyles.fieldWrapper}>
          <label htmlFor={iconId} className={fieldStyles.label}>Icon</label>
          <input
            id={iconId}
            className={fieldStyles.input}
            value={icon}
            onChange={e => setIcon(e.target.value)}
            placeholder="📚"
            maxLength={MAX_ICON}
            autoComplete="off"
          />
          <span className={styles.fieldHint}>An emoji shown next to the course. Leave blank for 📚.</span>
        </div>
        <p className={styles.fieldHint}>The course code can&apos;t be changed.</p>
      </form>
    </Modal>
  );
}
