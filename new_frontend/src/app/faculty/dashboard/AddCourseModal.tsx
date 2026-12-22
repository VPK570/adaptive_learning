"use client";

import React, { useId, useRef, useState } from 'react';
import Modal from '@/app/components/Modal';
import { coursesApi } from '@/lib/api/courses';
import { useToast } from '@/app/components/ToastContext';
import { getErrorMessage } from '@/lib/errors';
import fieldStyles from '@/app/components/FormField.module.css';
import styles from './Faculty.module.css';

// Limits mirror backend/app/schemas.py CourseCreate + validation.py.
const MAX_CODE = 20;
const MAX_NAME = 100;
const MAX_DESCRIPTION = 500;
const MAX_ICON = 10;
const CODE_PATTERN = /^[A-Za-z0-9_-]+$/;

export default function AddCourseModal({ isOpen, onClose, onSuccess, owners }: {
  isOpen: boolean;
  onClose: () => void;
  onSuccess: () => void;
  /** Admin only: faculty who can own the course. Shows an owner picker when given. */
  owners?: { email: string; name: string }[];
}) {
  const { showToast } = useToast();
  const formId = useId();
  const codeId = useId();
  const nameId = useId();
  const descId = useId();
  const iconId = useId();
  const ownerId = useId();
  const [ownerEmail, setOwnerEmail] = useState('');
  const [courseCode, setCourseCode] = useState('');
  const [courseName, setCourseName] = useState('');
  const [description, setDescription] = useState('');
  const [icon, setIcon] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [touched, setTouched] = useState(false);
  const inFlight = useRef(false);

  const code = courseCode.trim();
  const codeError = !code
    ? 'Course code is required.'
    : !CODE_PATTERN.test(code)
      ? 'Use only letters, numbers, "-" or "_" (no spaces).'
      : '';
  const nameError = courseName.trim() ? '' : 'Course name is required.';
  const descError = description.trim() ? '' : 'Description is required.';
  const hasErrors = !!(codeError || nameError || descError);

  const reset = () => {
    setCourseCode('');
    setCourseName('');
    setDescription('');
    setIcon('');
    setOwnerEmail('');
    setError('');
    setTouched(false);
  };

  const handleClose = () => {
    if (saving) return;
    reset();
    onClose();
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (inFlight.current) return;
    setTouched(true);
    if (hasErrors) return;
    inFlight.current = true;
    setSaving(true);
    setError('');
    try {
      await coursesApi.create({
        course_code: code.toUpperCase(),
        course_name: courseName.trim(),
        description: description.trim(),
        ...(icon.trim() ? { icon: icon.trim() } : {}),
        ...(owners && ownerEmail ? { owner_email: ownerEmail } : {}),
      });
      showToast('Course created successfully!', 'success');
      reset();
      onSuccess();
      onClose();
    } catch (err) {
      setError(getErrorMessage(err, 'Failed to create course. Please try again.'));
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  };

  const footer = (
    <>
      <button type="button" className={styles.secondaryBtn} onClick={handleClose} disabled={saving}>
        Cancel
      </button>
      <button type="submit" form={formId} className={styles.addBtn} disabled={saving} aria-busy={saving}>
        {saving ? 'Creating...' : 'Create Course'}
      </button>
    </>
  );

  const showErr = (msg: string) => touched && msg;

  return (
    <Modal isOpen={isOpen} onClose={handleClose} title="Add New Course" footer={footer}>
      <form id={formId} className={styles.modalForm} onSubmit={handleSubmit} noValidate>
        {error && <p className={styles.formError} role="alert">{error}</p>}

        <div className={fieldStyles.fieldWrapper}>
          <label htmlFor={codeId} className={fieldStyles.label}>Course Code *</label>
          <input
            id={codeId}
            className={fieldStyles.input}
            value={courseCode}
            onChange={e => setCourseCode(e.target.value.toUpperCase())}
            placeholder="e.g. CS101"
            maxLength={MAX_CODE}
            autoComplete="off"
            aria-invalid={!!showErr(codeError) || undefined}
            aria-describedby={`${codeId}-hint`}
          />
          <span id={`${codeId}-hint`} className={showErr(codeError) ? styles.fieldError : styles.fieldHint}>
            {showErr(codeError) || `Up to ${MAX_CODE} letters, numbers, "-" or "_". Used in links, can't be changed later.`}
          </span>
        </div>

        <div className={fieldStyles.fieldWrapper}>
          <label htmlFor={nameId} className={fieldStyles.label}>Course Name *</label>
          <input
            id={nameId}
            className={fieldStyles.input}
            value={courseName}
            onChange={e => setCourseName(e.target.value)}
            placeholder="e.g. Introduction to Computer Science"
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
            placeholder="Describe the course content and objectives..."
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
          <label htmlFor={iconId} className={fieldStyles.label}>Icon (optional)</label>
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

        {owners && (
          <div className={fieldStyles.fieldWrapper}>
            <label htmlFor={ownerId} className={fieldStyles.label}>Owner</label>
            <select
              id={ownerId}
              className={fieldStyles.input}
              value={ownerEmail}
              onChange={e => setOwnerEmail(e.target.value)}
              aria-describedby={`${ownerId}-hint`}
            >
              <option value="">Unassigned</option>
              {owners.map(o => (
                <option key={o.email} value={o.email}>{o.name} ({o.email})</option>
              ))}
            </select>
            <span id={`${ownerId}-hint`} className={styles.fieldHint}>
              The faculty member who manages its materials. You can change this later.
            </span>
          </div>
        )}
      </form>
    </Modal>
  );
}
