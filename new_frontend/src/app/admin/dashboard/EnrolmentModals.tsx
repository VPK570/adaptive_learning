"use client";

import React, { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import Modal from '@/app/components/Modal';
import DataTable from '@/app/components/DataTable';
import Dropzone from '@/app/components/Dropzone';
import { useToast } from '@/app/components/ToastContext';
import { adminApi, MAX_BULK_ENROL, type BulkEnrolResult, type CourseEnrolment } from '@/lib/api/admin';
import type { Course } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import styles from './Admin.module.css';

const HEADER_NAMES = new Set(['email', 'e-mail', 'email address', 'mail']);

/** Split one CSV line on commas, keeping quoted fields together. */
function splitCsvRow(line: string): string[] {
  const out: string[] = [];
  let cur = '';
  let quoted = false;
  for (let i = 0; i < line.length; i++) {
    const ch = line[i];
    if (ch === '"') {
      if (quoted && line[i + 1] === '"') { cur += '"'; i++; } else quoted = !quoted;
    } else if (ch === ',' && !quoted) {
      out.push(cur); cur = '';
    } else {
      cur += ch;
    }
  }
  out.push(cur);
  return out.map(c => c.trim());
}

/**
 * Pull email-like tokens out of pasted text or a CSV file. A CSV whose first row
 * names an "email" column contributes only that column; anything else is split
 * on commas, semicolons and whitespace. Validation happens on the server.
 */
export function parseEmailList(text: string): string[] {
  const lines = text.split(/\r?\n/).filter(l => l.trim());
  if (lines.length > 0) {
    const header = splitCsvRow(lines[0]).map(h => h.toLowerCase());
    const idx = header.findIndex(h => HEADER_NAMES.has(h));
    if (idx >= 0) {
      return lines.slice(1).map(l => splitCsvRow(l)[idx] ?? '').map(v => v.trim()).filter(Boolean);
    }
  }
  return text
    .split(/[\s,;]+/)
    .map(t => t.trim().replace(/^["'<]+|["'>]+$/g, ''))
    .filter(Boolean);
}

function plural(n: number, one: string, many = `${one}s`) {
  return `${n} ${n === 1 ? one : many}`;
}

function EmailGroup({ title, hint, items }: { title: string; hint?: string; items: string[] }) {
  if (items.length === 0) return null;
  return (
    <details className={styles.previewGroup} open={items.length <= 10}>
      <summary className={styles.previewSummary}>{title} ({items.length})</summary>
      {hint && <p className={styles.hint}>{hint}</p>}
      <ul className={styles.previewList}>
        {items.map(e => <li key={e}>{e}</li>)}
      </ul>
    </details>
  );
}

type Step = { kind: 'input' } | { kind: 'preview'; result: BulkEnrolResult } | { kind: 'done'; result: BulkEnrolResult };

export function BulkEnrolModal({ courses, initialCourse, onClose }: {
  courses: Course[];
  /** Pre-selects the course; the picker stays available. */
  initialCourse?: string;
  onClose: () => void;
}) {
  const [courseCode, setCourseCode] = useState(initialCourse ?? '');
  const [text, setText] = useState('');
  const [fileNote, setFileNote] = useState('');
  const [inputError, setInputError] = useState('');
  const [step, setStep] = useState<Step>({ kind: 'input' });
  const queryClient = useQueryClient();
  const { showToast } = useToast();

  const emails = parseEmailList(text);
  const course = courses.find(c => c.course_code === courseCode);
  const courseLabel = course ? `${course.course_name} (${course.course_code})` : courseCode;

  const previewMutation = useMutation({
    mutationFn: () => adminApi.bulkEnrol(courseCode, emails, true),
    onSuccess: (result) => setStep({ kind: 'preview', result }),
  });
  const confirmMutation = useMutation({
    mutationFn: (list: string[]) => adminApi.bulkEnrol(courseCode, list, false),
    onSuccess: (result) => {
      queryClient.invalidateQueries({ queryKey: ['admin-course-enrolments', courseCode] });
      queryClient.invalidateQueries({ queryKey: ['admin-user-courses'] });
      showToast(`Enrolled ${plural(result.enrolled, 'student')} in ${courseCode}`, 'success');
      setStep({ kind: 'done', result });
    },
  });
  const busy = previewMutation.isPending || confirmMutation.isPending;

  const onFiles = async (files: File[]) => {
    const file = files[0];
    if (!file) return;
    try {
      const found = parseEmailList(await file.text());
      if (found.length === 0) {
        setInputError(`No email addresses found in "${file.name}".`);
        return;
      }
      setText(prev => [prev.trim(), found.join('\n')].filter(Boolean).join('\n'));
      setFileNote(`Added ${plural(found.length, 'email')} from ${file.name}.`);
      setInputError('');
    } catch {
      setInputError(`Could not read "${file.name}".`);
    }
  };

  const preview = (e: React.FormEvent) => {
    e.preventDefault();
    if (!courseCode) { setInputError('Pick a course.'); return; }
    if (course && !course.owner_email) { setInputError('Assign a faculty owner to this course before enrolling students.'); return; }
    if (emails.length === 0) { setInputError('Paste at least one email address or upload a CSV.'); return; }
    if (emails.length > MAX_BULK_ENROL) {
      setInputError(`That's ${emails.length} entries. Enrol at most ${MAX_BULK_ENROL} at a time.`);
      return;
    }
    setInputError('');
    previewMutation.mutate();
  };

  let body: React.ReactNode;
  if (step.kind === 'input') {
    body = (
      <form className={styles.formStack} onSubmit={preview} noValidate>
        <div className={styles.field}>
          <label className={styles.label} htmlFor="bulk-course">Course</label>
          <select
            id="bulk-course"
            value={courseCode}
            onChange={e => { setCourseCode(e.target.value); previewMutation.reset(); }}
          >
            <option value="" disabled>Select a course</option>
            {courses.map(c => (
              <option key={c.course_code} value={c.course_code} disabled={!c.owner_email}>
                {c.course_name} ({c.course_code}){!c.owner_email && ' · no faculty yet'}
              </option>
            ))}
          </select>
        </div>
        <div className={styles.field}>
          <label className={styles.label} htmlFor="bulk-emails">Student emails</label>
          <textarea
            id="bulk-emails"
            className={styles.textarea}
            rows={6}
            value={text}
            onChange={e => { setText(e.target.value); setFileNote(''); }}
            placeholder={'one@university.edu\ntwo@university.edu, three@university.edu'}
            aria-describedby="bulk-emails-hint"
          />
          <p id="bulk-emails-hint" className={styles.hint} aria-live="polite">
            Separate with commas, spaces or new lines. {emails.length > 0 && plural(emails.length, 'entry', 'entries') + ' found.'}
          </p>
        </div>
        <Dropzone
          onDrop={onFiles}
          accept=".csv,.txt,text/csv,text/plain"
          maxSizeMB={1}
          multiple={false}
          title="Or drop a CSV here"
          helper="Use an “email” column, or one email per line."
          onReject={reasons => setInputError(reasons.join(' '))}
        />
        {fileNote && <p className={styles.hint} role="status">{fileNote}</p>}
        {(inputError || previewMutation.isError) && (
          <div className={styles.formError} role="alert">
            {inputError || getErrorMessage(previewMutation.error, 'Could not check these emails')}
          </div>
        )}
        <div className={styles.modalActions}>
          <button type="button" onClick={onClose} className={styles.btnSecondary} disabled={busy}>Cancel</button>
          <button type="submit" className={styles.btnPrimary} disabled={busy}>
            {previewMutation.isPending ? 'Checking...' : 'Preview'}
          </button>
        </div>
      </form>
    );
  } else if (step.kind === 'preview') {
    const r = step.result;
    const notStudent = r.not_student.map(n => `${n.email} (${n.role})`);
    body = (
      <div className={styles.formStack}>
        <p className={styles.confirmText}>
          {r.to_enrol.length > 0
            ? <>Ready to enrol <strong>{plural(r.to_enrol.length, 'student')}</strong> in {courseLabel}. Existing enrolments are kept.</>
            : <>No one new to enrol in {courseLabel}.</>}
        </p>
        <div className={styles.previewBox}>
          <EmailGroup title="Will be enrolled" items={r.to_enrol} />
          <EmailGroup title="Already enrolled" items={r.already_enrolled} />
          <EmailGroup
            title="No account"
            hint="These emails have no account. Add them on the Users tab, then enrol them."
            items={r.unknown}
          />
          <EmailGroup title="Not students" hint="Only student accounts can be enrolled." items={notStudent} />
          <EmailGroup title="Not valid email addresses" items={r.invalid} />
          <EmailGroup title="Listed more than once" hint="Each is enrolled once." items={r.duplicates} />
        </div>
        {confirmMutation.isError && (
          <div className={styles.formError} role="alert">
            {getErrorMessage(confirmMutation.error, 'Failed to enrol students')}
          </div>
        )}
        <div className={styles.modalActions}>
          <button
            type="button"
            onClick={() => { confirmMutation.reset(); setStep({ kind: 'input' }); }}
            className={styles.btnSecondary}
            disabled={busy}
          >
            Back
          </button>
          <button
            type="button"
            className={styles.btnPrimary}
            disabled={busy || r.to_enrol.length === 0}
            onClick={() => confirmMutation.mutate(r.to_enrol)}
          >
            {confirmMutation.isPending ? 'Enrolling...' : `Enrol ${plural(r.to_enrol.length, 'student')}`}
          </button>
        </div>
      </div>
    );
  } else {
    const r = step.result;
    const skipped = r.unknown.length + r.not_student.length + r.invalid.length;
    body = (
      <div className={styles.formStack}>
        <p className={styles.confirmText} role="status">
          Enrolled <strong>{plural(r.enrolled, 'student')}</strong> in {courseLabel}.
          {r.already_enrolled.length > 0 && ` ${r.already_enrolled.length} already enrolled.`}
          {skipped > 0 && ` ${plural(skipped, 'email')} skipped.`}
        </p>
        <EmailGroup title="No account" items={r.unknown} />
        <div className={styles.modalActions}>
          <button
            type="button"
            className={styles.btnSecondary}
            onClick={() => { setText(''); setFileNote(''); previewMutation.reset(); confirmMutation.reset(); setStep({ kind: 'input' }); }}
          >
            Enrol more
          </button>
          <button type="button" onClick={onClose} className={styles.btnPrimary}>Done</button>
        </div>
      </div>
    );
  }

  return (
    <Modal isOpen onClose={onClose} title="Bulk enrol students" busy={busy}>
      {body}
    </Modal>
  );
}

export function CourseStudentsModal({ course, onClose, onAddStudents }: {
  course: Course;
  onClose: () => void;
  onAddStudents: () => void;
}) {
  const [pendingRemove, setPendingRemove] = useState<CourseEnrolment | null>(null);
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const queryKey = ['admin-course-enrolments', course.course_code];
  const { data = [], isLoading, isError, error, refetch } = useQuery({
    queryKey,
    queryFn: () => adminApi.listCourseEnrolments(course.course_code),
  });
  const removeMutation = useMutation({
    mutationFn: (row: CourseEnrolment) => adminApi.removeCourseEnrolment(course.course_code, row.email),
    onSuccess: (_d, row) => {
      queryClient.invalidateQueries({ queryKey });
      queryClient.invalidateQueries({ queryKey: ['admin-user-courses'] });
      showToast(`Removed ${row.email} from ${course.course_code}`, 'success');
      setPendingRemove(null);
    },
  });

  const columns = [
    {
      key: 'name',
      label: 'Student',
      render: (val: string, row: CourseEnrolment) => (
        <div className={styles.userInfo}>
          <span className={styles.userName}>{val}</span>
          <span className={styles.userEmail}>{row.email}</span>
        </div>
      ),
    },
    {
      key: 'email',
      label: 'Actions',
      render: (_val: string, row: CourseEnrolment) => (
        <button
          type="button"
          className={`${styles.actionBtn} ${styles.actionDanger}`}
          onClick={() => { removeMutation.reset(); setPendingRemove(row); }}
        >
          Remove
        </button>
      ),
    },
  ];

  return (
    <Modal isOpen onClose={onClose} title={`Students in ${course.course_code}`}>
      <div className={styles.formStack}>
        <div className={styles.toolbar}>
          <p className={styles.resultCount} aria-live="polite">
            {isLoading || isError ? course.course_name : `${plural(data.length, 'student')} enrolled in ${course.course_name}`}
          </p>
          <button type="button" className={`${styles.btnPrimary} ${styles.toolbarAction}`}
            onClick={onAddStudents}
            disabled={!course.owner_email}
            title={course.owner_email ? undefined : 'Assign a faculty owner first'}
          >
            + Add students
          </button>
        </div>
        <div className={styles.courseList}>
          <DataTable
            ariaLabel={`Students in ${course.course_code}`}
            columns={columns}
            data={data}
            rowKey={(r: CourseEnrolment) => r.email}
            isLoading={isLoading}
            error={isError ? getErrorMessage(error, 'Could not load enrolled students.') : undefined}
            onRetry={() => refetch()}
            emptyMessage="No students enrolled yet."
            skeletonRows={3}
          />
        </div>
        <div className={styles.modalActions}>
          <button type="button" onClick={onClose} className={styles.btnSecondary}>Close</button>
        </div>
      </div>

      {pendingRemove && (
        <Modal
          isOpen
          onClose={() => setPendingRemove(null)}
          title={`Remove ${pendingRemove.name}?`}
          busy={removeMutation.isPending}
        >
          <div className={styles.formStack}>
            <p className={styles.confirmText}>
              {pendingRemove.email} will lose access to {course.course_name}. Their past activity is kept.
            </p>
            {removeMutation.isError && (
              <div className={styles.formError} role="alert">
                {getErrorMessage(removeMutation.error, 'Failed to remove student')}
              </div>
            )}
            <div className={styles.modalActions}>
              <button
                type="button"
                className={styles.btnSecondary}
                onClick={() => setPendingRemove(null)}
                disabled={removeMutation.isPending}
              >
                Cancel
              </button>
              <button
                type="button"
                className={styles.btnDanger}
                onClick={() => removeMutation.mutate(pendingRemove)}
                disabled={removeMutation.isPending}
              >
                {removeMutation.isPending ? 'Removing...' : 'Remove'}
              </button>
            </div>
          </div>
        </Modal>
      )}
    </Modal>
  );
}
