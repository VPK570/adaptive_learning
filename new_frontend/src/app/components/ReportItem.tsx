"use client";

import React, { useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, Hand } from 'lucide-react';
import { roadmapApi } from '@/lib/api/roadmap';
import type { ReportReason } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { REPORT_REASONS } from '@/lib/units';
import Modal from './Modal';
import { useToast } from './ToastContext';
import { Button, Notice } from './ui';
import styles from './ReportItem.module.css';

/** Folding the slip and passing it on. Same as in ReportItem.module.css. */
const PASS_ON_MS = 720;
const MAX_NOTE = 300;

/**
 * "Report this card" or "Report this question" (#209). The report is a slip of paper: the student circles what
 * is wrong, and sending it folds the slip and passes it on. It carries no name, and says so.
 */
export default function ReportItem({ course, itemId, kind, about, onFixed }: {
  course: string;
  itemId: string;
  kind: 'card' | 'question';
  /** The question, for screen readers, where a page has several of these. */
  about?: string;
  /** Faculty had changed it already: the page has an old version. */
  onFixed?: () => void;
}) {
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const queryKey = ['my-reports', course];
  const { data: mine } = useQuery({ queryKey, queryFn: () => roadmapApi.myReports(course), staleTime: 60_000 });
  const reported = mine?.includes(itemId);
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState<ReportReason | null>(null);
  const [note, setNote] = useState('');
  const [passing, setPassing] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);

  const close = () => {
    clearTimeout(timer.current);
    setOpen(false);
    setPassing(false);
  };
  const send = useMutation({
    mutationFn: () => roadmapApi.report(course, itemId, reason!, note.trim()),
    onSuccess: ({ status }) => {
      if (status === 'fixed') {
        close();
        showToast(`Your faculty has already changed this ${kind} since you got it`, 'info');
        onFixed?.();
        return;
      }
      queryClient.setQueryData<string[]>(queryKey, list => [...(list ?? []), itemId]);
      const done = () => { close(); showToast('Report sent', 'success'); };
      if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return done();
      setPassing(true);
      timer.current = setTimeout(done, PASS_ON_MS);
    },
  });
  const reasons = REPORT_REASONS.filter(r => kind === 'question' || r.value !== 'ambiguous');
  const complete = !!reason && (reason !== 'other' || !!note.trim());

  const label = reported ? 'Reported' : `Report this ${kind}`;

  return (
    <>
      <Button size="sm" variant="quiet" aria-label={about && `${label}: ${about}`} aria-disabled={reported || undefined} onClick={() => { if (!reported) { send.reset(); setOpen(true); } }}>
        {reported ? <Check size={16} aria-hidden="true" /> : <Hand size={16} aria-hidden="true" />}
        {label}
      </Button>
      <Modal
        isOpen={open}
        onClose={close}
        title={`What’s wrong with this ${kind}?`}
        busy={send.isPending}
        footer={!passing && (
          <>
            <Button onClick={close} disabled={send.isPending}>Cancel</Button>
            <Button variant="primary" busy={send.isPending} disabled={!complete || send.isPending} onClick={() => send.mutate()}>Send report</Button>
          </>
        )}
      >
        {passing ? (
          <div className={styles.passing} aria-hidden="true">
            <div className={styles.folded}>
              <p>{REPORT_REASONS.find(r => r.value === reason)?.label}</p>
              <span className={styles.flap} />
            </div>
          </div>
        ) : (
          <div className={styles.slip}>
            {send.isError && <Notice>{getErrorMessage(send.error, 'Couldn’t send the report. Try again.')}</Notice>}
            <fieldset className={styles.reasons}>
              <legend>Circle what fits best.</legend>
              {reasons.map(r => (
                <label key={r.value}>
                  <input type="radio" name="report-reason" checked={reason === r.value} onChange={() => setReason(r.value)} />
                  <span>
                    {r.label}
                    {reason === r.value && (
                      <svg viewBox="0 0 200 40" preserveAspectRatio="none" aria-hidden="true">
                        <path d="M150 3C96 -1 18 2 5 15C-6 29 44 38 104 37.500C168 37 199 29 196 17C192 5 128 1 74 5" />
                      </svg>
                    )}
                  </span>
                </label>
              ))}
            </fieldset>
            <label className={styles.noteLabel}>
              {reason === 'other' ? 'What is it?' : 'Anything to add? (optional)'}
              <textarea className={styles.note} rows={3} maxLength={MAX_NOTE} value={note} onChange={e => setNote(e.target.value)} />
            </label>
            <p className={styles.unsigned}>Not signed. Your faculty sees what you write here, but not who wrote it.</p>
          </div>
        )}
      </Modal>
    </>
  );
}
