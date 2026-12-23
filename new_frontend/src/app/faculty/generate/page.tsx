"use client";

import React, { useState, useCallback, useEffect, useMemo, useRef } from 'react';
import dynamic from 'next/dynamic';
import { useRouter, useSearchParams } from 'next/navigation';
import Link from 'next/link';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronLeft, Plus, Trash2, X } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import FormField from '@/app/components/FormField';
import Modal from '@/app/components/Modal';
import MultiSelect from '@/app/components/MultiSelect';
import { useToast } from '@/app/components/ToastContext';
import { Button, ButtonLink, CoursePicker, Empty, Loading, Notice, PageHead, ToggleChips } from '@/app/components/ui';
import { paperApi, saveBlob } from '@/lib/api/paper';
import { coursesApi } from '@/lib/api/courses';
import type { GeneratedPaper, PaperQuestionEdit, PaperSectionSpec, SavedPaperSummary } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { curriculumQuery } from '@/lib/queries';
import { BLOOM_LEVELS, duration as formatDuration, friendlyDate } from '@/lib/study';
import { curriculumTopicOptions } from '@/lib/topics';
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

/** The generator URL; `paper` opens a saved paper in the preview so it survives a reload. */
const generatorUrl = (course: string, paperId?: string) => {
  const params = new URLSearchParams();
  if (course) params.set('course', course);
  if (paperId) params.set('paper', paperId);
  const query = params.toString();
  return `/faculty/generate${query ? `?${query}` : ''}`;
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
  const router = useRouter();
  const queryClient = useQueryClient();
  /** The saved paper being read; in the URL, so it survives a reload. */
  const paperParam = searchParams.get('paper') || '';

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
  const [openError, setOpenError] = useState<{ id: string; message: string } | null>(null);
  const [toDelete, setToDelete] = useState<SavedPaperSummary | null>(null);
  const [deleting, setDeleting] = useState(false);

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

  const { data: curriculum, isLoading: topicsLoading, isError: topicsError, refetch: refetchTopics } = useQuery({
    ...curriculumQuery(effectiveCourse),
    enabled: !!effectiveCourse,
  });

  const { data: savedPapers = [], isLoading: papersLoading, isError: papersError, refetch: refetchPapers } = useQuery({
    queryKey: ['papers', effectiveCourse],
    queryFn: ({ signal }) => paperApi.list(effectiveCourse, signal),
    enabled: !!effectiveCourse,
    staleTime: 30_000,
  });
  const refreshPapers = useCallback(() => queryClient.invalidateQueries({ queryKey: ['papers'] }), [queryClient]);

  // Open the paper named in the URL (after generating, from the list, or on reload).
  useEffect(() => {
    if (!paperParam || paper?.id === paperParam) return;
    const controller = new AbortController();
    paperApi.get(paperParam, controller.signal)
      .then(loaded => {
        setPaper(loaded);
        if (loaded.courseCode) setCourseCode(loaded.courseCode.toUpperCase());
      })
      .catch(e => {
        if (!controller.signal.aborted) {
          setOpenError({ id: paperParam, message: getErrorMessage(e, 'Couldn’t open this paper.') });
        }
      });
    return () => controller.abort();
  }, [paperParam, paper?.id]);

  const openPaper = (id: string) => router.push(generatorUrl(effectiveCourse, id));
  const closePaper = () => router.push(generatorUrl(paper?.courseCode || effectiveCourse));

  const topicOptions = useMemo(() => curriculumTopicOptions(curriculum), [curriculum]);
  const topicNames = useMemo(() => new Map(topicOptions.map(o => [o.value, o.label])), [topicOptions]);

  // Selected topic ids, without any that are not part of the current course's syllabus.
  const activeTopics = useMemo(() => selectedTopics.filter(id => topicNames.has(id)), [selectedTopics, topicNames]);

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
        topic_ids: activeTopics,
        topic_id_distribution: topicDistribution,
        difficulty_distribution: difficultyDist,
        sections: blueprint,
        bloom_levels: levels,
      }, controller.signal);
      setPaper(result);
      refreshPapers();
      // Left the page while it was written: it's in the saved papers, so don't pull the user back.
      if (!controller.signal.aborted) router.push(generatorUrl(effectiveCourse, result.id));
    } catch (e) {
      if (!controller.signal.aborted) setError(getErrorMessage(e, 'Couldn’t write the paper. Try again.'));
    } finally {
      inFlight.current = false;
      abortRef.current = null;
      setGenerating(false);
    }
  }, [canGenerate, selectedBloom, activeTopics, topicMarks, sections, effectiveCourse, totalMarks, durationNum, difficultyDist, refreshPapers, router]);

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

  // Question edits go to the saved copy; the reply is the whole stored paper. Errors are
  // reported here and re-thrown so the preview keeps the editor (or the old question).
  const paperId = paper?.id;
  const handleEditQuestion = useCallback(async (sectionIndex: number, questionIndex: number, edit: PaperQuestionEdit) => {
    if (!paperId) return;
    try {
      setPaper(await paperApi.editQuestion(paperId, sectionIndex, questionIndex, edit));
      refreshPapers();
      showToast('Question saved', 'success');
    } catch (e) {
      showToast(getErrorMessage(e, 'Couldn’t save the question.'), 'error');
      throw e;
    }
  }, [paperId, refreshPapers, showToast]);

  const handleRegenerateQuestion = useCallback(async (sectionIndex: number, questionIndex: number) => {
    if (!paperId) return;
    try {
      setPaper(await paperApi.regenerateQuestion(paperId, sectionIndex, questionIndex));
      refreshPapers();
      showToast('Question replaced', 'success');
    } catch (e) {
      showToast(getErrorMessage(e, 'Couldn’t write a new question. Try again.'), 'error');
      throw e;
    }
  }, [paperId, refreshPapers, showToast]);

  const confirmDelete = async () => {
    if (!toDelete || deleting) return;
    setDeleting(true);
    try {
      await paperApi.remove(toDelete.paper_id);
      if (paper?.id === toDelete.paper_id) setPaper(null);
      setToDelete(null);
      refreshPapers();
      showToast('Paper deleted', 'success');
    } catch (e) {
      showToast(getErrorMessage(e, 'Couldn’t delete the paper.'), 'error');
    } finally {
      setDeleting(false);
    }
  };

  if (paperParam) {
    const failed = openError?.id === paperParam;
    return (
      <AppShell role="faculty" nav="generate">
        <button type="button" className={styles.back} onClick={closePaper}>
          <ChevronLeft size={18} aria-hidden="true" />Question papers
        </button>
        {paper?.id === paperParam ? (
          <PaperPreview
            key={paperParam}
            courseTitle={courseLabel || paper.title}
            paper={paper}
            onExport={handleExport}
            exporting={exporting}
            onEditQuestion={handleEditQuestion}
            onRegenerateQuestion={handleRegenerateQuestion}
          />
        ) : failed ? (
          <Notice>{openError.message}</Notice>
        ) : (
          <Loading label="Opening the paper" lines={6} />
        )}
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
      <Link href={`/faculty/course/${encodeURIComponent(effectiveCourse)}?tab=curriculum`} className={styles.link}>Upload and approve one</Link> to pick topics.
    </span>
  );

  return (
    <AppShell role="faculty" nav="generate">
      <PageHead
        title="Question papers"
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
                    searchPlaceholder="Search topics or modules"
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
                          <span>{topicNames.get(topic)}</span>
                          <input
                            type="number"
                            min={0}
                            max={LIMITS.totalMarksMax}
                            inputMode="numeric"
                            placeholder="Auto"
                            aria-label={`Marks for ${topicNames.get(topic)}`}
                            value={topicMarks[topic] ?? ''}
                            onChange={(e) => {
                              const v = e.target.value;
                              setTopicMarks(prev => ({ ...prev, [topic]: v === '' ? '' : String(clampInt(v, 0, LIMITS.totalMarksMax)) }));
                            }}
                          />
                          <button type="button" className={styles.iconBtn} onClick={() => removeTopic(topic)} aria-label={`Remove ${topicNames.get(topic)}`}>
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

          {effectiveCourse && (
            <section className={styles.saved} aria-labelledby="saved-title">
              <h2 id="saved-title" className={styles.title}>Saved papers</h2>
              {papersLoading ? (
                <Loading label="Loading saved papers" />
              ) : papersError ? (
                <Notice onRetry={() => refetchPapers()}>Couldn’t load the saved papers.</Notice>
              ) : savedPapers.length === 0 ? (
                <p className={styles.hint}>Papers you write for this course are kept here.</p>
              ) : (
                <ul className={styles.savedList}>
                  {savedPapers.map(p => (
                    <li key={p.paper_id}>
                      <span className={styles.savedText}>
                        <span className={styles.savedName}>{p.title}</span>
                        <span className={styles.savedDate}>{p.total_marks} marks, {p.question_count} questions. {friendlyDate(p.created_at)}{p.created_at && ` at ${new Date(p.created_at).toLocaleTimeString(undefined, { timeStyle: 'short' })}`}</span>
                      </span>
                      <Button size="sm" onClick={() => openPaper(p.paper_id)} aria-label={`Open paper ${p.title}`}>Open</Button>
                      <button type="button" className={styles.iconBtn} onClick={() => setToDelete(p)} aria-label={`Delete paper ${p.title}`} title="Delete">
                        <Trash2 size={17} aria-hidden="true" />
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          )}
        </>
      )}

      <Modal
        isOpen={!!toDelete}
        onClose={() => setToDelete(null)}
        title="Delete paper?"
        busy={deleting}
        footer={
          <>
            <Button onClick={() => setToDelete(null)} disabled={deleting}>Cancel</Button>
            <Button variant="danger" onClick={confirmDelete} busy={deleting} disabled={deleting}>Delete</Button>
          </>
        }
      >
        <p>“{toDelete?.title}” and any edits you made to it are deleted for good.</p>
      </Modal>
    </AppShell>
  );
}
