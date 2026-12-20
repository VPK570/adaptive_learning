"use client";

import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { ShieldAlert } from 'lucide-react';
import Badge from '@/app/components/Badge';
import { coursesApi } from '@/lib/api/courses';
import type { GuardrailLogEntry } from '@/lib/api/types';
import styles from './UploadMaterials.module.css';

const LAYER_LABEL: Record<string, string> = {
  L2_subject_gate: 'Subject match',
  L3_gatekeeper: 'Gatekeeper',
  L3_fallback: 'Fallback policy',
  L5_output_check: 'Answer check',
};

function scopeBadge(entry: GuardrailLogEntry) {
  if (entry.scope === 'on_subject_unsupported') {
    return <Badge variant="solid" color="secondary">Beyond notes</Badge>;
  }
  return <Badge variant="solid" color="error">Refused</Badge>;
}

function formatTime(ts: string | null): string {
  if (!ts) return '';
  const d = new Date(ts);
  return Number.isNaN(d.getTime()) ? ts : d.toLocaleString();
}

/** Read-only list of refused and beyond-the-notes questions for one course. */
export default function GuardrailLogPanel({ courseCode }: { courseCode: string }) {
  const { data, isLoading, isError } = useQuery({
    queryKey: ['guardrail-log', courseCode],
    queryFn: () => coursesApi.getGuardrailLog(courseCode),
    staleTime: 30_000,
  });

  if (isLoading) {
    return (
      <div className={styles.loadingContainer}>
        <div className={styles.spinner} />
      </div>
    );
  }
  if (isError || !data) {
    return <p className={styles.logEmpty}>Could not load the guardrail log.</p>;
  }

  const repeat = data.per_student.filter(s => s.off_subject >= 3);

  return (
    <div className={styles.logPanel}>
      <p className={styles.logIntro}>
        Questions the tutor refused as unrelated to this course, and questions it answered from general
        knowledge because they go beyond the course materials. Read-only.
      </p>

      {repeat.length > 0 && (
        <div className={styles.flagWarning}>
          <ShieldAlert size={16} />
          <span>
            Repeated off-subject attempts:{' '}
            {repeat.map(s => `${s.student} (${s.off_subject})`).join(', ')}
          </span>
        </div>
      )}

      {data.entries.length === 0 ? (
        <p className={styles.logEmpty}>No refused or out-of-scope questions yet.</p>
      ) : (
        <ul className={styles.logList}>
          {data.entries.map((e, i) => (
            <li key={i} className={styles.logItem}>
              <div className={styles.logItemHeader}>
                {scopeBadge(e)}
                <span className={styles.logMeta}>
                  {e.student} · {formatTime(e.timestamp)}
                  {e.layer ? ` · ${LAYER_LABEL[e.layer] ?? e.layer}` : ''}
                </span>
              </div>
              <p className={styles.logQuestion}>{e.question}</p>
              {e.reason && <p className={styles.logReason}>{e.reason}</p>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
