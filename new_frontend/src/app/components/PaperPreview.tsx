import React, { useState } from 'react';
import { Download, FileCode, KeyRound } from 'lucide-react';
import BloomPill from './BloomPill';
import type { GeneratedPaper } from '@/lib/api/types';
import styles from './PaperPreview.module.css';

type Props = {
  courseTitle: string;
  paper: GeneratedPaper | null;
  onExport: (format: 'pdf' | 'latex') => void;
  exporting?: string;
};

export default function PaperPreview({ courseTitle, paper, onExport, exporting = '' }: Props) {
  const [showAnswers, setShowAnswers] = useState(false);
  const sections = paper?.sections || [];
  const hasQuestions = sections.some(section => section.questions.length > 0);

  return (
    <div className={styles.paperContainer}>
      <div className={styles.actionBar}>
        <span className={styles.docTitle}>{courseTitle} - Question Paper</span>
        <div className={styles.actions}>
          <button type="button" className={styles.secondaryBtn} onClick={() => setShowAnswers(prev => !prev)} disabled={!hasQuestions} aria-pressed={showAnswers}>
            <KeyRound size={16} />
            <span>{showAnswers ? 'Hide' : 'Show'} Answer Key</span>
          </button>
          <button type="button" className={styles.secondaryBtn} onClick={() => onExport('latex')} disabled={!hasQuestions || !!exporting}>
            <FileCode size={16} />
            <span>{exporting === 'latex' ? 'Exporting...' : 'LaTeX'}</span>
          </button>
          <button type="button" className={styles.primaryBtn} onClick={() => onExport('pdf')} disabled={!hasQuestions || !!exporting}>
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
                  {section.questions.map((q, i) => (
                    <div key={i} className={styles.questionBlock}>
                      <div className={styles.questionHeader}>
                        <span className={styles.qNumber}>Q{i + 1}.</span>
                        <div className={styles.qMeta}>
                          {q.bloom?.[0] && <BloomPill tier={q.bloom[0]} />}
                          <span className={styles.qMarks}>{q.marks} marks</span>
                        </div>
                      </div>
                      <p className={styles.qText}>{q.text}</p>
                      {q.options?.length > 0 && (
                        <ol className={styles.options} type="A">
                          {q.options.map((option, optionIndex) => (
                            <li key={optionIndex}>{option}</li>
                          ))}
                        </ol>
                      )}
                    </div>
                  ))}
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
