import React, { useState } from 'react';
import { StudyText } from './Markdown';
import { Button, Empty, PageHead } from './ui';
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
    <>
      <PageHead
        title="Question paper"
        actions={
          <>
            <Button onClick={() => setShowAnswers(prev => !prev)} disabled={!hasQuestions} aria-pressed={showAnswers}>
              {showAnswers ? 'Hide answers' : 'Show answers'}
            </Button>
            <Button onClick={() => onExport('latex')} busy={exporting === 'latex'} disabled={!hasQuestions || !!exporting}>Download LaTeX</Button>
            <Button variant="primary" onClick={() => onExport('pdf')} busy={exporting === 'pdf'} disabled={!hasQuestions || !!exporting}>Download PDF</Button>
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
                {section.questions.map((q, i) => (
                  <li key={i}>
                    <span className={styles.number}>{i + 1}.</span>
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
                    </div>
                    <span className={styles.marks}>
                      {q.marks} {q.marks === 1 ? 'mark' : 'marks'}
                      {q.bloom?.[0] && <span title="Bloom’s level">{q.bloom[0]}</span>}
                    </span>
                  </li>
                ))}
              </ol>
            </section>
          ))}
        </article>
      )}
    </>
  );
}
