"use client";

import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { Empty, Loading, Notice, Tag } from '@/app/components/ui';
import { coursesApi } from '@/lib/api/courses';
import styles from './UploadMaterials.module.css';

const LAYER_LABEL: Record<string, string> = {
  L2_subject_gate: 'Subject match',
  L3_gatekeeper: 'Gatekeeper',
  L3_fallback: 'Fallback policy',
  L5_output_check: 'Answer check',
};

function formatTime(ts: string | null): string {
  if (!ts) return '';
  const d = new Date(ts);
  return Number.isNaN(d.getTime()) ? ts : d.toLocaleString(undefined, { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' });
}

/** Read-only list of refused and beyond-the-notes questions for one course. */
export default function GuardrailLogPanel({ courseCode }: { courseCode: string }) {
  const { data, isLoading, isFetching, refetch } = useQuery({
    queryKey: ['guardrail-log', courseCode],
    queryFn: () => coursesApi.getGuardrailLog(courseCode),
    staleTime: 30_000,
  });

  if (isLoading) return <Loading label="Loading held-back questions" />;
  if (!data) return <Notice onRetry={() => refetch()} retrying={isFetching}>Couldn’t load the held-back questions.</Notice>;

  const repeat = data.per_student.filter(s => s.off_subject >= 3);

  return (
    <div className={styles.log}>
      <p className={styles.hint}>
        Questions the tutor refused because they aren’t about this course, and ones it answered from general knowledge
        because your notes don’t cover them.
      </p>

      {repeat.length > 0 && (
        <Notice tone="warn">Asked off-topic questions several times: {repeat.map(s => `${s.student} (${s.off_subject})`).join(', ')}</Notice>
      )}

      {data.entries.length === 0 ? (
        <Empty>Nothing held back so far.</Empty>
      ) : (
        <ul className={styles.docs}>
          {data.entries.map((e, i) => (
            <li key={i}>
              <div className={styles.docText}>
                <p className={styles.question}>{e.question}</p>
                <p className={styles.hint}>
                  {e.student}, {formatTime(e.timestamp)}.{e.layer ? ` Caught by: ${(LAYER_LABEL[e.layer] ?? e.layer).toLowerCase()}.` : ''} {e.reason}
                </p>
              </div>
              {e.scope === 'on_subject_unsupported' ? <Tag tone="warn">Not in your notes</Tag> : <Tag tone="bad">Refused</Tag>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
