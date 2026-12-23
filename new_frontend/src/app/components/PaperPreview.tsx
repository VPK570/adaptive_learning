import React, { useId, useState } from 'react';
import { Pencil, RefreshCw } from 'lucide-react';
import FormField from './FormField';
import { StudyText } from './Markdown';
import { Button, Empty, Notice, PageHead } from './ui';
import type { GeneratedPaper, PaperQuestion, PaperQuestionEdit } from '@/lib/api/types';
import styles from './PaperPreview.module.css';

/** Mirrors backend/app/schemas.py. */
const MARKS_MAX = 50;

type Props = {
  courseTitle: string;
  paper: GeneratedPaper | null;
  onExport: (format: 'pdf' | 'latex') => void;
  exporting?: string;
  /** Save a hand edit of one question. Reject to keep the editor open. Omit to disable editing. */
  onEditQuestion?: (sectionIndex: number, questionIndex: number, edit: PaperQuestionEdit) => Promise<void>;
  /** Replace one question with a newly written one. Omit to hide the action. */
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
    <>
      <PageHead
        title="Question paper"
        actions={
          <>
            <Button onClick={() => setShowAnswers(prev => !prev)} disabled={!hasQuestions} aria-pressed={showAnswers}>
              {showAnswers ? 'Hide answers' : 'Show answers'}
            </Button>
            <Button onClick={() => onExport('latex')} busy={exporting === 'latex'} disabled={!hasQuestions || !!exporting || !!busy}>Download LaTeX</Button>
            <Button variant="primary" onClick={() => onExport('pdf')} busy={exporting === 'pdf'} disabled={!hasQuestions || !!exporting || !!busy}>Download PDF</Button>
          </>
        }
      >
        Read it through before you use it. The questions are written by AI from your materials.
      </PageHead>

      {!hasQuestions ? (
        <Empty title="No questions came back">Go back, loosen the topics or levels, and try again.</Empty>
      ) : (
        <article className={styles.document}>
          <header className={styles.paperHead}>
            <h2>{courseTitle}</h2>
            <p>
              <span>{paper.durationMins > 0 ? `Time: ${paper.durationMins} minutes` : ''}</span>
              <span>Maximum marks: {paper.totalMarks}</span>
            </p>
          </header>

          {sections.map((section, sectionIndex) => (
            <section key={sectionIndex} className={styles.section}>
              <h3>{section.label}</h3>
              {section.instructions && <p className={styles.instructions}>{section.instructions}</p>}
              <ol className={styles.questions}>
                {section.questions.map((q, i) => {
                  const key = `${sectionIndex}-${i}`;
                  const isEditing = editing === key;
                  const isBusy = busy?.key === key;
                  const regenerating = isBusy && busy?.kind === 'regenerate';
                  return (
                    <li key={i} aria-busy={isBusy || undefined}>
                      <span className={styles.number}>{i + 1}.</span>
                      {isEditing ? (
                        <form className={styles.edit} onSubmit={(e) => { e.preventDefault(); void saveEdit(sectionIndex, i, q); }}>
                          <div>
                            <label className={styles.label} htmlFor={`${formId}-text`}>Question</label>
                            <textarea
                              id={`${formId}-text`}
                              rows={3}
                              value={draft.text}
                              onChange={(e) => setDraft(d => ({ ...d, text: e.target.value }))}
                              aria-invalid={draft.text.trim() === '' || undefined}
                              autoFocus
                            />
                          </div>
                          <FormField
                            className={styles.editMarks}
                            label="Marks"
                            type="number"
                            min={1}
                            max={MARKS_MAX}
                            value={draft.marks}
                            onChange={(e) => setDraft(d => ({ ...d, marks: e.target.value }))}
                          />
                          <div>
                            <label className={styles.label} htmlFor={`${formId}-answer`}>
                              {q.options?.length ? 'Answer, word for word as in the options' : 'Answer'}
                            </label>
                            <textarea
                              id={`${formId}-answer`}
                              rows={3}
                              value={draft.answer}
                              onChange={(e) => setDraft(d => ({ ...d, answer: e.target.value }))}
                            />
                          </div>
                          {!draftValid && <Notice>Write the question and give it 1 to {MARKS_MAX} marks.</Notice>}
                          <div className={styles.editActions}>
                            <Button onClick={() => setEditing(null)} disabled={isBusy}>Cancel</Button>
                            <Button type="submit" variant="primary" busy={isBusy} disabled={!draftValid || isBusy}>Save</Button>
                          </div>
                        </form>
                      ) : (
                        <div>
                          <div><StudyText text={q.text} /></div>
                          {q.options?.length > 0 && (
                            <ol className={styles.options} type="A">
                              {q.options.map((option, optionIndex) => <li key={optionIndex}><StudyText text={option} /></li>)}
                            </ol>
                          )}
                          {showAnswers && (
                            <p className={styles.answer}><strong>Answer:</strong> <StudyText text={q.answer || 'none was given.'} /></p>
                          )}
                          {regenerating && <p className={styles.status} role="status">Writing a new question…</p>}
                        </div>
                      )}
                      {!isEditing && (
                        <div className={styles.marks}>
                          {q.marks} {q.marks === 1 ? 'mark' : 'marks'}
                          {q.bloom?.[0] && <span title="Bloom’s level">{q.bloom[0]}</span>}
                          {(onEditQuestion || onRegenerateQuestion) && (
                            <div className={styles.tools}>
                              {onEditQuestion && (
                                <button
                                  type="button"
                                  onClick={() => startEdit(key, q)}
                                  disabled={!!busy || editing !== null}
                                  aria-label={`Edit question ${i + 1} of ${section.label}`}
                                  title="Edit"
                                >
                                  <Pencil size={16} aria-hidden="true" />
                                </button>
                              )}
                              {onRegenerateQuestion && (
                                <button
                                  type="button"
                                  onClick={() => void regenerate(sectionIndex, i)}
                                  disabled={!!busy || editing !== null}
                                  aria-label={`Replace question ${i + 1} of ${section.label}`}
                                  title="Replace with a new question on the same topic"
                                >
                                  <RefreshCw size={16} aria-hidden="true" />
                                </button>
                              )}
                            </div>
                          )}
                        </div>
                      )}
                    </li>
                  );
                })}
              </ol>
            </section>
          ))}
        </article>
      )}
    </>
  );
}
