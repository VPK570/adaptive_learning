import React, { useId, useState } from 'react';
import { Download, FileCode, KeyRound, Loader, Pencil, RefreshCw } from 'lucide-react';
import BloomPill from './BloomPill';
import type { GeneratedPaper, PaperQuestion, PaperQuestionEdit } from '@/lib/api/types';
import styles from './PaperPreview.module.css';

const MARKS_MAX = 50;

type Props = {
  courseTitle: string;
  paper: GeneratedPaper | null;
  onExport: (format: 'pdf' | 'latex') => void;
  exporting?: string;
  /** Save a hand edit of one question. Reject to keep the editor open. Omit to disable editing. */
  onEditQuestion?: (sectionIndex: number, questionIndex: number, edit: PaperQuestionEdit) => Promise<void>;
  /** Replace one question with a newly generated one. Omit to hide the action. */
  onRegenerateQuestion?: (sectionIndex: number, questionIndex: number) => Promise<void>;
};

type Draft = { text: string; marks: string; answer: string };

export default function PaperPreview({
  courseTitle, paper, onExport, exporting = '', onEditQuestion, onRegenerateQuestion,
}: Props) {
  const [showAnswers, setShowAnswers] = useState(false);
  // One question action at a time: each reply carries the whole stored paper.
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft>({ text: '', marks: '', answer: '' });
  const [busy, setBusy] = useState<{ key: string; kind: 'save' | 'regenerate' } | null>(null);
  const formId = useId();
  const sections = paper?.sections || [];
  const hasQuestions = sections.some(section => section.questions.length > 0);

  const marksNum = Number(draft.marks);
  const draftValid = draft.text.trim() !== '' && Number.isInteger(marksNum) && marksNum >= 1 && marksNum <= MARKS_MAX;

  const startEdit = (key: string, q: PaperQuestion) => {
    setEditing(key);
    setDraft({ text: q.text, marks: String(q.marks), answer: q.answer || '' });
  };

  const saveEdit = async (sectionIndex: number, questionIndex: number, q: PaperQuestion) => {
    if (!onEditQuestion || !draftValid || busy) return;
    const edit: PaperQuestionEdit = {};
    if (draft.text.trim() !== q.text) edit.question = draft.text.trim();
    if (marksNum !== q.marks) edit.marks = marksNum;
    if (draft.answer.trim() !== (q.answer || '')) edit.answer = draft.answer.trim();
    if (Object.keys(edit).length === 0) {
      setEditing(null);
      return;
    }
    const key = `${sectionIndex}-${questionIndex}`;
    setBusy({ key, kind: 'save' });
    try {
      await onEditQuestion(sectionIndex, questionIndex, edit);
      setEditing(null);
    } catch {
      // The page reports the error; keep the draft so nothing typed is lost.
    } finally {
      setBusy(null);
    }
  };

  const regenerate = async (sectionIndex: number, questionIndex: number) => {
    if (!onRegenerateQuestion || busy) return;
    setBusy({ key: `${sectionIndex}-${questionIndex}`, kind: 'regenerate' });
    try {
      await onRegenerateQuestion(sectionIndex, questionIndex);
    } catch {
      // Reported by the page; the old question stays.
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className={styles.paperContainer}>
      <div className={styles.actionBar}>
        <span className={styles.docTitle}>{courseTitle} - Question Paper</span>
        <div className={styles.actions}>
          <button type="button" className={styles.secondaryBtn} onClick={() => setShowAnswers(prev => !prev)} disabled={!hasQuestions} aria-pressed={showAnswers}>
            <KeyRound size={16} />
            <span>{showAnswers ? 'Hide' : 'Show'} Answer Key</span>
          </button>
          <button type="button" className={styles.secondaryBtn} onClick={() => onExport('latex')} disabled={!hasQuestions || !!exporting || !!busy}>
            <FileCode size={16} />
            <span>{exporting === 'latex' ? 'Exporting...' : 'LaTeX'}</span>
          </button>
          <button type="button" className={styles.primaryBtn} onClick={() => onExport('pdf')} disabled={!hasQuestions || !!exporting || !!busy}>
            <Download size={16} />
            <span>{exporting === 'pdf' ? 'Exporting...' : 'Export PDF'}</span>
          </button>
        </div>
      </div>

      {!hasQuestions ? (
        <div className={styles.documentWrapper}>
          <div className={styles.document}>
            <p style={{ textAlign: 'center', color: 'var(--color-on-surface-variant)', padding: 'var(--space-10)' }}>No questions generated yet.</p>
          </div>
        </div>
      ) : (
        <div className={styles.documentWrapper}>
          <div className={styles.document}>
            <h1 className={styles.paperTitle}>{courseTitle}</h1>
            <h2 className={styles.paperSubtitle}>Generated Question Paper</h2>
            <p className={styles.paperMeta}>
              Maximum Marks: {paper.totalMarks}
              {paper.durationMins > 0 ? ` · Duration: ${paper.durationMins} minutes` : ''}
            </p>

            {sections.map((section, sectionIndex) => (
              <div key={sectionIndex} className={styles.sectionBlock}>
                <h3 className={styles.sectionHeading}>{section.label}</h3>
                {section.instructions && <p className={styles.sectionInstructions}>{section.instructions}</p>}
                <div className={styles.questionList}>
                  {section.questions.map((q, i) => {
                    const key = `${sectionIndex}-${i}`;
                    const isEditing = editing === key;
                    const isBusy = busy?.key === key;
                    const regenerating = isBusy && busy?.kind === 'regenerate';
                    return (
                    <div key={i} className={`${styles.questionBlock} ${regenerating ? styles.questionBusy : ''}`} aria-busy={isBusy || undefined}>
                      <div className={styles.questionHeader}>
                        <span className={styles.qNumber}>Q{i + 1}.</span>
                        <div className={styles.qMeta}>
                          {q.bloom?.[0] && <BloomPill tier={q.bloom[0]} />}
                          <span className={styles.qMarks}>{q.marks} marks</span>
                          {!isEditing && (onEditQuestion || onRegenerateQuestion) && (
                            <span className={styles.qActions}>
                              {onEditQuestion && (
                                <button
                                  type="button"
                                  className={styles.qActionBtn}
                                  onClick={() => startEdit(key, q)}
                                  disabled={!!busy || (editing !== null && editing !== key)}
                                  aria-label={`Edit question ${i + 1} of ${section.label}`}
                                  title="Edit question"
                                >
                                  <Pencil size={16} />
                                </button>
                              )}
                              {onRegenerateQuestion && (
                                <button
                                  type="button"
                                  className={styles.qActionBtn}
                                  onClick={() => regenerate(sectionIndex, i)}
                                  disabled={!!busy || editing !== null}
                                  aria-label={`Regenerate question ${i + 1} of ${section.label}`}
                                  title="Regenerate this question (same topic, Bloom level and marks)"
                                >
                                  {regenerating ? <Loader size={16} className={styles.spin} /> : <RefreshCw size={16} />}
                                </button>
                              )}
                            </span>
                          )}
                        </div>
                      </div>
                      {regenerating && (
                        <p className={styles.qStatus} role="status">Writing a new question…</p>
                      )}
                      {isEditing ? (
                        <form
                          className={styles.editForm}
                          onSubmit={(e) => { e.preventDefault(); saveEdit(sectionIndex, i, q); }}
                        >
                          <label className={styles.editLabel} htmlFor={`${formId}-${key}-text`}>Question</label>
                          <textarea
                            id={`${formId}-${key}-text`}
                            className={styles.editInput}
                            rows={3}
                            value={draft.text}
                            onChange={(e) => setDraft(d => ({ ...d, text: e.target.value }))}
                            aria-invalid={draft.text.trim() === '' || undefined}
                            autoFocus
                          />
                          <label className={styles.editLabel} htmlFor={`${formId}-${key}-marks`}>Marks</label>
                          <input
                            id={`${formId}-${key}-marks`}
                            className={`${styles.editInput} ${styles.editMarks}`}
                            type="number"
                            min={1}
                            max={MARKS_MAX}
                            inputMode="numeric"
                            value={draft.marks}
                            onChange={(e) => setDraft(d => ({ ...d, marks: e.target.value }))}
                            aria-invalid={!(Number.isInteger(marksNum) && marksNum >= 1 && marksNum <= MARKS_MAX) || undefined}
                          />
                          <label className={styles.editLabel} htmlFor={`${formId}-${key}-answer`}>
                            {q.options?.length ? 'Answer (text of the correct option)' : 'Model answer'}
                          </label>
                          <textarea
                            id={`${formId}-${key}-answer`}
                            className={styles.editInput}
                            rows={3}
                            value={draft.answer}
                            onChange={(e) => setDraft(d => ({ ...d, answer: e.target.value }))}
                          />
                          {!draftValid && (
                            <p className={styles.editError}>Enter the question text and 1–{MARKS_MAX} marks.</p>
                          )}
                          <div className={styles.editActions}>
                            <button type="button" className={styles.secondaryBtn} onClick={() => setEditing(null)} disabled={isBusy}>
                              Cancel
                            </button>
                            <button type="submit" className={styles.primaryBtn} disabled={!draftValid || isBusy}>
                              {isBusy ? 'Saving...' : 'Save'}
                            </button>
                          </div>
                        </form>
                      ) : (
                        <p className={styles.qText}>{q.text}</p>
                      )}
                      {!isEditing && q.options?.length > 0 && (
                        <ol className={styles.options} type="A">
                          {q.options.map((option, optionIndex) => (
                            <li key={optionIndex}>{option}</li>
                          ))}
                        </ol>
                      )}
                    </div>
                    );
                  })}
                </div>
              </div>
            ))}

            {showAnswers && (
              <div className={styles.answerKey}>
                <h3 className={styles.sectionHeading}>Answer Key</h3>
                {sections.map((section, sectionIndex) => (
                  <div key={sectionIndex} className={styles.answerSection}>
                    <h4 className={styles.answerSectionTitle}>{section.label}</h4>
                    {section.questions.map((q, i) => (
                      <p key={i} className={styles.answerItem}>
                        <strong>Q{i + 1}.</strong> {q.answer || 'No answer provided.'}
                      </p>
                    ))}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
