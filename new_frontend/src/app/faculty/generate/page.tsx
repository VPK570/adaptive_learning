"use client";

import React, { useState, useCallback, useEffect, useMemo, useRef } from 'react';
import dynamic from 'next/dynamic';
import { useSearchParams } from 'next/navigation';
import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { ChevronLeft, Plus, X } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import FormField from '@/app/components/FormField';
import MultiSelect, { type MultiSelectOption } from '@/app/components/MultiSelect';
import { useToast } from '@/app/components/ToastContext';
import { Button, ButtonLink, CoursePicker, Empty, Loading, Notice, PageHead, ToggleChips } from '@/app/components/ui';
import { paperApi, saveBlob } from '@/lib/api/paper';
import { coursesApi } from '@/lib/api/courses';
import type { GeneratedPaper, PaperSectionSpec } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { BLOOM_LEVELS, duration as formatDuration } from '@/lib/study';
import styles from './Generate.module.css';

const PaperPreview = dynamic(() => import('@/app/components/PaperPreview'), { ssr: false });

const BLOOM_LEVEL_MAP: Record<string, number> = {
  Remember: 1, Understand: 2, Apply: 3,
  Analyze: 4, Evaluate: 5, Create: 6,
};

// Limits mirror backend/app/schemas.py (PaperRequest / PaperSectionSpec).
const LIMITS = {
  durationMin: 10,
  durationMax: 360,
  totalMarksMax: 500,
  sectionsMax: 10,
  perSectionMax: 50,
  marksPerQMax: 50,
};

type QuestionType = 'mcq' | 'short_answer' | 'long_answer';
type SectionDraft = { id: string; type: QuestionType; questions: number; marksPerQ: number };

const defaultSections: SectionDraft[] = [
  { id: 'sec-1', type: 'mcq', questions: 10, marksPerQ: 2 },
  { id: 'sec-2', type: 'short_answer', questions: 6, marksPerQ: 5 },
  { id: 'sec-3', type: 'long_answer', questions: 5, marksPerQ: 10 },
];

const sectionTitle = (index: number) => `Section ${String.fromCharCode(65 + index)}`;

const clampInt = (raw: string, min: number, max: number) => {
  const n = parseInt(raw, 10);
  if (Number.isNaN(n)) return min;
  return Math.max(min, Math.min(max, n));
};

/**
 * Whole-number input that can be emptied while typing. Clamping each keystroke turned a cleared
 * field into its minimum, so replacing 10 with 5 by hand gave 15.
 */
function useNumberDraft(value: number, min: number, max: number, onCommit: (n: number) => void) {
  const [text, setText] = useState<string | null>(null);
  return {
    value: text ?? String(value),
    onChange: (e: React.ChangeEvent<HTMLInputElement>) => {
      const raw = e.target.value;
      setText(raw);
      // Totals stay live while the text is a valid value; anything else waits for blur.
      if (/^\d+$/.test(raw) && Number(raw) >= min && Number(raw) <= max) onCommit(Number(raw));
    },
    onBlur: () => {
      if (text !== null && text.trim() !== '') onCommit(clampInt(text, min, max));
      setText(null);
    },
  };
}

function SectionNumber({ value, max, onCommit }: { value: number; max: number; onCommit: (n: number) => void }) {
  const draft = useNumberDraft(value, 1, max, onCommit);
  return <input type="number" min="1" max={max} {...draft} />;
}

function PercentField({ label, value, onCommit }: { label: string; value: number; onCommit: (n: number) => void }) {
  const { onBlur, ...draft } = useNumberDraft(value, 0, 100, onCommit);
  // FormField has no onBlur; React's bubbles.
  return <div onBlur={onBlur}><FormField label={label} type="number" min="0" max="100" {...draft} /></div>;
}

export default function QuestionPaperGenerator() {
  const searchParams = useSearchParams();
  const { showToast } = useToast();

  const [step, setStep] = useState<'configure' | 'preview'>('configure');
  const [courseCode, setCourseCode] = useState(() => (searchParams.get('course') || '').toUpperCase());
  const [duration, setDuration] = useState('180');
  const [selectedTopics, setSelectedTopics] = useState<string[]>([]);
  const [topicMarks, setTopicMarks] = useState<Record<string, string>>({});
  const [difficultyDist, setDifficultyDist] = useState({ easy: 30, medium: 50, hard: 20 });
  const [bloomLevels, setBloomLevels] = useState<Record<string, boolean>>({
    Remember: true, Understand: true, Apply: true,
    Analyze: false, Evaluate: false, Create: false,
  });
  const [sections, setSections] = useState<SectionDraft[]>(defaultSections);
  const [paper, setPaper] = useState<GeneratedPaper | null>(null);
  const [generating, setGenerating] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [exporting, setExporting] = useState('');
  const [error, setError] = useState('');
  const [showErrors, setShowErrors] = useState(false);

  const inFlight = useRef(false);
  const abortRef = useRef<AbortController | null>(null);
  const nextSectionId = useRef(defaultSections.length + 1);

  // Abort any in-flight generation if the user leaves the page.
  useEffect(() => () => abortRef.current?.abort(), []);

  useEffect(() => {
    if (!generating) return;
    const started = Date.now();
    const t = setInterval(() => setElapsed(Math.floor((Date.now() - started) / 1000)), 1000);
    return () => clearInterval(t);
  }, [generating]);

  const { data: courses = [], isLoading: coursesLoading, isError: coursesFailed, refetch: refetchCourses } = useQuery({
    queryKey: ['courses', 'faculty'],
    queryFn: ({ signal }) => coursesApi.list(signal),
    staleTime: 30_000,
  });

  const coursesError = coursesFailed && courses.length === 0;

  // Only accept a course the faculty actually owns; auto-pick when there is exactly one.
  const effectiveCourse = courses.some(c => c.course_code === courseCode)
    ? courseCode
    : courses.length === 1 ? courses[0].course_code : '';
  const course = courses.find(c => c.course_code === effectiveCourse);
  const courseLabel = course ? `${course.course_code}: ${course.course_name}` : '';

  const { data: rawTopics = [], isLoading: topicsLoading, isError: topicsError, refetch: refetchTopics } = useQuery({
    queryKey: ['topics', effectiveCourse],
    queryFn: () => coursesApi.getStructuredTopics(effectiveCourse),
    enabled: !!effectiveCourse,
    staleTime: 30_000,
  });

  const topicOptions = useMemo<MultiSelectOption[]>(() => {
    const seen = new Set<string>();
    const out: MultiSelectOption[] = [];
    for (const t of rawTopics as { topic_name?: string; subtopics?: string[] }[]) {
      const name = (t?.topic_name || '').trim();
      if (!name || seen.has(name)) continue;
      seen.add(name);
      out.push({
        value: name,
        label: name,
        description: t.subtopics?.length ? t.subtopics.join(', ') : undefined,
      });
    }
    return out;
  }, [rawTopics]);

  // Ignore stale selections that are not part of the current course's topics.
  const activeTopics = useMemo(() => {
    const valid = new Set(topicOptions.map(o => o.value));
    return selectedTopics.filter(t => valid.has(t));
  }, [selectedTopics, topicOptions]);

  const handleCourseChange = (code: string) => {
    setCourseCode(code);
    setSelectedTopics([]);
    setTopicMarks({});
  };

  // ── Derived validation ──────────────────────────────────────────
  const totalMarks = sections.reduce((sum, s) => sum + s.questions * s.marksPerQ, 0);
  const durationNum = Number(duration);
  const durationValid = Number.isInteger(durationNum) && durationNum >= LIMITS.durationMin && durationNum <= LIMITS.durationMax;
  const difficultySum = difficultyDist.easy + difficultyDist.medium + difficultyDist.hard;
  const selectedBloom = Object.entries(bloomLevels).filter(([, v]) => v).map(([level]) => level);
  const allocated = activeTopics.reduce((sum, t) => sum + (parseInt(topicMarks[t], 10) || 0), 0);

  const errors: string[] = [];
  if (!effectiveCourse) errors.push('Pick a course.');
  if (!durationValid) errors.push(`Duration must be a whole number between ${LIMITS.durationMin} and ${LIMITS.durationMax} minutes.`);
  if (difficultySum !== 100) errors.push(`Difficulty split must add up to 100% (currently ${difficultySum}%).`);
  if (selectedBloom.length === 0) errors.push("Select at least one Bloom's level.");
  if (sections.length === 0) errors.push('Add at least one section.');
  if (totalMarks > LIMITS.totalMarksMax) errors.push(`Total marks cannot exceed ${LIMITS.totalMarksMax} (currently ${totalMarks}).`);
  if (allocated > totalMarks) errors.push(`Topic marks (${allocated}) exceed the paper total (${totalMarks}).`);
  const canGenerate = errors.length === 0;

  // ── Handlers ────────────────────────────────────────────────────
  const toggleBloom = (level: string) => {
    setBloomLevels(prev => ({ ...prev, [level]: !prev[level] }));
  };

  const removeSection = (id: string) => {
    setSections(prev => prev.filter(s => s.id !== id));
  };

  const addSection = () => {
    setSections(prev => prev.length >= LIMITS.sectionsMax ? prev : [
      ...prev,
      { id: `sec-${nextSectionId.current++}`, type: 'short_answer', questions: 5, marksPerQ: 5 },
    ]);
  };

  const updateSection = (id: string, patch: Partial<SectionDraft>) => {
    setSections(prev => prev.map(s => s.id === id ? { ...s, ...patch } : s));
  };

  const setDifficulty = (level: 'easy' | 'medium' | 'hard', value: number) => {
    setDifficultyDist(prev => ({ ...prev, [level]: value }));
  };

  const removeTopic = (topic: string) => {
    setSelectedTopics(prev => prev.filter(t => t !== topic));
  };

  const handleGenerate = useCallback(async () => {
    if (inFlight.current) return;
    if (!canGenerate) {
      setShowErrors(true);
      return;
    }
    inFlight.current = true;
    const controller = new AbortController();
    abortRef.current = controller;
    setGenerating(true);
    setElapsed(0);
    setError('');
    try {
      const levels = selectedBloom.map(level => BLOOM_LEVEL_MAP[level]).filter((v): v is number => v !== undefined);
      const topicDistribution: Record<string, number> = {};
      for (const t of activeTopics) {
        const m = parseInt(topicMarks[t], 10);
        if (m > 0) topicDistribution[t] = m;
      }
      const blueprint: PaperSectionSpec[] = sections.map((section, i) => ({
        name: sectionTitle(i),
        question_type: section.type,
        count: section.questions,
        marks_per_question: section.marksPerQ,
      }));
      const result = await paperApi.generate({
        course_code: effectiveCourse,
        total_marks: totalMarks,
        duration_mins: durationNum,
        difficulty: 'Mixed',
        topics: activeTopics,
        topic_distribution: topicDistribution,
        difficulty_distribution: difficultyDist,
        sections: blueprint,
        bloom_levels: levels,
      }, controller.signal);
      setPaper(result);
      setStep('preview');
    } catch (e) {
      if (!controller.signal.aborted) setError(getErrorMessage(e, 'Couldn’t write the paper. Try again.'));
    } finally {
      inFlight.current = false;
      abortRef.current = null;
      setGenerating(false);
    }
  }, [canGenerate, selectedBloom, activeTopics, topicMarks, sections, effectiveCourse, totalMarks, durationNum, difficultyDist]);

  const cancelGenerate = () => {
    abortRef.current?.abort();
    showToast('Cancelled', 'info');
  };

  const handleExport = useCallback(async (format: 'pdf' | 'latex') => {
    if (!paper || exporting) return;
    setExporting(format);
    try {
      const blob = await paperApi.export(paper, format);
      saveBlob(blob, `${paper.title || effectiveCourse || 'paper'}-question-paper.${format === 'pdf' ? 'pdf' : 'tex'}`);
    } catch (e) {
      showToast(getErrorMessage(e, 'Couldn’t download the paper. Try again.'), 'error');
    } finally {
      setExporting('');
    }
  }, [paper, exporting, effectiveCourse, showToast]);

  if (step === 'preview' && paper) {
    return (
      <AppShell role="faculty" nav="generate">
        <button type="button" className={styles.back} onClick={() => setStep('configure')}>
          <ChevronLeft size={18} aria-hidden="true" />Change the settings
        </button>
        <PaperPreview courseTitle={courseLabel || paper.title} paper={paper} onExport={handleExport} exporting={exporting} />
      </AppShell>
    );
  }

  const topicsEmptyState = topicsError ? (
    <span role="alert">
      Couldn’t load topics for this course.{' '}
      <button type="button" className={styles.link} onClick={() => refetchTopics()}>Try again</button>
    </span>
  ) : (
    <span>
      This course has no syllabus yet, so the paper covers all its notes.{' '}
      <Link href={`/faculty/course/${encodeURIComponent(effectiveCourse)}?tab=curriculum`} className={styles.link}>Upload a syllabus</Link> to pick topics.
    </span>
  );

  return (
    <AppShell role="faculty" nav="generate">
      <PageHead
        title="Question papers"
        actions={paper && <Button onClick={() => setStep('preview')}>See the last paper</Button>}
      >
        Set the shape of the paper. The questions are written from your course notes, with an answer for each.
      </PageHead>

      {coursesLoading ? (
        <Loading label="Loading your courses" lines={6} />
      ) : coursesError ? (
        <Notice onRetry={() => refetchCourses()}>Couldn’t load your courses.</Notice>
      ) : courses.length === 0 ? (
        <Empty title="No courses yet" action={<ButtonLink variant="primary" href="/faculty/dashboard">Go to your courses</ButtonLink>}>
          Add a course and its notes first.
        </Empty>
      ) : (
        <>
          <CoursePicker courses={courses} value={effectiveCourse} onChange={handleCourseChange} />
          <div className={styles.layout}>
            <div className={styles.form}>
              <section className={styles.block}>
                <h2 className={styles.title}>What it covers</h2>
                {effectiveCourse ? (
                  <MultiSelect
                    label="Topics"
                    options={topicOptions}
                    value={activeTopics}
                    onChange={setSelectedTopics}
                    placeholder="The whole course"
                    searchPlaceholder="Search topics"
                    noResultsText="No topics match your search"
                    itemNoun="topics"
                    loading={topicsLoading}
                    emptyState={topicsEmptyState}
                  />
                ) : <p className={styles.hint}>Pick a course above to choose its topics.</p>}

                {activeTopics.length > 0 && (
                  <div>
                    <p className={styles.rowHead}>
                      <span className={styles.label}>Marks per topic, if you want to set them</span>
                      <span className={allocated > totalMarks ? styles.over : styles.hint} aria-live="polite">{allocated} of {totalMarks} marks given out</span>
                    </p>
                    <ul className={styles.topics}>
                      {activeTopics.map(topic => (
                        <li key={topic}>
                          <span>{topic}</span>
                          <input
                            type="number"
                            min={0}
                            max={LIMITS.totalMarksMax}
                            inputMode="numeric"
                            placeholder="Auto"
                            aria-label={`Marks for ${topic}`}
                            value={topicMarks[topic] ?? ''}
                            onChange={(e) => {
                              const v = e.target.value;
                              setTopicMarks(prev => ({ ...prev, [topic]: v === '' ? '' : String(clampInt(v, 0, LIMITS.totalMarksMax)) }));
                            }}
                          />
                          <button type="button" className={styles.iconBtn} onClick={() => removeTopic(topic)} aria-label={`Remove ${topic}`}>
                            <X size={18} aria-hidden="true" />
                          </button>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </section>

              <section className={styles.block}>
                <h2 className={styles.title}>Sections</h2>
                {sections.length === 0 && <p className={styles.hint}>No sections. Add one to build the paper.</p>}
                <ul className={styles.sections}>
                  {sections.map((section, index) => (
                    <li key={section.id}>
                      <h3 className={styles.sectionName}>{sectionTitle(index)}</h3>
                      <label>
                        <span className={styles.label}>Question type</span>
                        <select value={section.type} onChange={(e) => updateSection(section.id, { type: e.target.value as QuestionType })}>
                          <option value="mcq">Multiple choice</option>
                          <option value="short_answer">Short answer</option>
                          <option value="long_answer">Long answer</option>
                        </select>
                      </label>
                      <label>
                        <span className={styles.label}>Questions</span>
                        <SectionNumber value={section.questions} max={LIMITS.perSectionMax} onCommit={n => updateSection(section.id, { questions: n })} />
                      </label>
                      <label>
                        <span className={styles.label}>Marks each</span>
                        <SectionNumber value={section.marksPerQ} max={LIMITS.marksPerQMax} onCommit={n => updateSection(section.id, { marksPerQ: n })} />
                      </label>
                      <button type="button" className={styles.iconBtn} onClick={() => removeSection(section.id)} aria-label={`Remove ${sectionTitle(index)}`}>
                        <X size={18} aria-hidden="true" />
                      </button>
                    </li>
                  ))}
                </ul>
                <Button size="sm" onClick={addSection} disabled={sections.length >= LIMITS.sectionsMax}><Plus size={16} aria-hidden="true" />Add section</Button>
              </section>

              <section className={styles.block}>
                <h2 className={styles.title}>Difficulty</h2>
                <ToggleChips
                  label="Bloom’s levels"
                  options={BLOOM_LEVELS.map(b => ({ value: b.label, label: b.label }))}
                  selected={selectedBloom}
                  onToggle={toggleBloom}
                  hint={selectedBloom.length === 0 ? <span className={styles.over}>Pick at least one level.</span> : undefined}
                />
                <div>
                  <div className={styles.split}>
                    <PercentField label="Easy, %" value={difficultyDist.easy} onCommit={n => setDifficulty('easy', n)} />
                    <PercentField label="Medium, %" value={difficultyDist.medium} onCommit={n => setDifficulty('medium', n)} />
                    <PercentField label="Hard, %" value={difficultyDist.hard} onCommit={n => setDifficulty('hard', n)} />
                  </div>
                  {difficultySum !== 100 && <p className={styles.over} aria-live="polite">These add up to {difficultySum}%. Make them 100%.</p>}
                </div>
              </section>
            </div>

            <aside className={styles.summary} aria-label="Paper summary">
              <p className={styles.total}>{totalMarks} marks</p>
              <p className={styles.hint}>
                {sections.reduce((n, s) => n + s.questions, 0)} questions in {sections.length} {sections.length === 1 ? 'section' : 'sections'}, on{' '}
                {activeTopics.length ? `${activeTopics.length} ${activeTopics.length === 1 ? 'topic' : 'topics'}` : 'the whole course'}.
              </p>
              <FormField
                label="Time allowed, in minutes"
                type="number"
                value={duration}
                onChange={(e) => setDuration(e.target.value)}
                min={LIMITS.durationMin}
                max={LIMITS.durationMax}
                error={durationValid ? undefined : `Enter ${LIMITS.durationMin} to ${LIMITS.durationMax} minutes.`}
              />
              {showErrors && !canGenerate && (
                <Notice>
                  <ul className={styles.errors}>{errors.map(msg => <li key={msg}>{msg}</li>)}</ul>
                </Notice>
              )}
              <Button variant="primary" size="lg" wide onClick={handleGenerate} busy={generating} disabled={generating}>
                {generating ? 'Writing the paper…' : 'Write paper'}
              </Button>
              {generating && (
                <div className={styles.progress} role="status">
                  <span>
                    {formatDuration(elapsed)} so far.{elapsed >= 20 && ' Long papers can take a few minutes.'}
                  </span>
                  <Button size="sm" variant="quiet" onClick={cancelGenerate}>Cancel</Button>
                </div>
              )}
              {error && <Notice>{error}</Notice>}
            </aside>
          </div>
        </>
      )}
    </AppShell>
  );
}
