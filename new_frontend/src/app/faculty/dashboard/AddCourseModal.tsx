"use client";

import React, { useId, useRef, useState } from 'react';
import Modal from '@/app/components/Modal';
import { coursesApi } from '@/lib/api/courses';
import { useToast } from '@/app/components/ToastContext';
import { getErrorMessage } from '@/lib/errors';
import { CourseIconPicker } from '@/app/components/CourseIcon';
import FormField from '@/app/components/FormField';
import { Button, Notice } from '@/app/components/ui';
import fieldStyles from '@/app/components/FormField.module.css';
import styles from './Faculty.module.css';

// Limits mirror backend/app/schemas.py CourseCreate + validation.py.
const MAX_CODE = 20;
const MAX_NAME = 100;
const MAX_DESCRIPTION = 500;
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
  const ownerId = useId();
  const [ownerEmail, setOwnerEmail] = useState('');
  const [courseCode, setCourseCode] = useState('');
  const [courseName, setCourseName] = useState('');
  const [description, setDescription] = useState('');
  const [icon, setIcon] = useState('book');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [touched, setTouched] = useState(false);
  const inFlight = useRef(false);

  const code = courseCode.trim();
  const codeError = !code
    ? 'Enter a course code.'
    : !CODE_PATTERN.test(code)
      ? 'Use only letters, numbers, "-" or "_" (no spaces).'
      : '';
  const nameError = courseName.trim() ? '' : 'Enter a course name.';
  const descError = description.trim() ? '' : 'Enter a short description.';
  const hasErrors = !!(codeError || nameError || descError);

  const reset = () => {
    setCourseCode('');
    setCourseName('');
    setDescription('');
    setIcon('book');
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
    if (hasErrors) {
      document.getElementById(codeError ? codeId : nameError ? nameId : descId)?.focus();
      return;
    }
    inFlight.current = true;
    setSaving(true);
    setError('');
    try {
      await coursesApi.create({
        course_code: code.toUpperCase(),
        course_name: courseName.trim(),
        description: description.trim(),
        icon,
        ...(owners && ownerEmail ? { owner_email: ownerEmail } : {}),
      });
      showToast('Course added', 'success');
      reset();
      onSuccess();
      onClose();
    } catch (err) {
      setError(getErrorMessage(err, 'Couldn’t add the course. Try again.'));
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  };

  const footer = (
    <>
      <Button onClick={handleClose} disabled={saving}>Cancel</Button>
      <Button type="submit" form={formId} variant="primary" busy={saving} disabled={saving}>Add course</Button>
    </>
  );

  const showErr = (msg: string) => (touched && msg) || undefined;

  return (
    <Modal isOpen={isOpen} onClose={handleClose} title="Add course" footer={footer} busy={saving}>
      <form id={formId} className={styles.modalForm} onSubmit={handleSubmit} noValidate>
        {error && <Notice>{error}</Notice>}
        <FormField
          id={codeId}
          label="Course code"
          value={courseCode}
          onChange={e => setCourseCode(e.target.value.toUpperCase())}
          placeholder="CS101"
          maxLength={MAX_CODE}
          autoComplete="off"
          required
          error={showErr(codeError)}
          hint="Letters, numbers, - or _. It’s used in links and can’t be changed later."
        />
        <FormField
          id={nameId}
          label="Course name"
          value={courseName}
          onChange={e => setCourseName(e.target.value)}
          placeholder="Introduction to Computer Science"
          maxLength={MAX_NAME}
          required
          error={showErr(nameError)}
        />
        <div>
          <label htmlFor={descId} className={fieldStyles.label}>Description</label>
          <textarea
            id={descId}
            value={description}
            onChange={e => setDescription(e.target.value)}
            placeholder="What students will learn"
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
        {owners && (
          <div>
            <label htmlFor={ownerId} className={fieldStyles.label}>Owner</label>
            <select id={ownerId} value={ownerEmail} onChange={e => setOwnerEmail(e.target.value)} aria-describedby={`${ownerId}-hint`}>
              <option value="">Unassigned</option>
              {owners.map(o => <option key={o.email} value={o.email}>{o.name} ({o.email})</option>)}
            </select>
            <span id={`${ownerId}-hint`} className={fieldStyles.hint}>
              The faculty member who looks after its notes. Students can join once there is one.
            </span>
          </div>
        )}
      </form>
    </Modal>
  );
}
