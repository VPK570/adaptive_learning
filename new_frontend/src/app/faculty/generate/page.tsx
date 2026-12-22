"use client";

import React, { useState, useCallback, useEffect, useId, useMemo, useRef } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import Link from 'next/link';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Wand2, Settings, FileText, Loader, Plus, X, Trash2 } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import Modal from '@/app/components/Modal';
import FormField from '@/app/components/FormField';
import CheckboxCard from '@/app/components/CheckboxCard';
import RemovableSection from '@/app/components/RemovableSection';
import MultiSelect from '@/app/components/MultiSelect';
import { curriculumTopicOptions } from '@/lib/topics';
import dynamic from 'next/dynamic';
const PaperPreview = dynamic(() => import('@/app/components/PaperPreview'), { ssr: false });
import BloomPill from '@/app/components/BloomPill';
import { useToast } from '@/app/components/ToastContext';
import { paperApi, saveBlob } from '@/lib/api/paper';
import { coursesApi } from '@/lib/api/courses';
import { getErrorMessage } from '@/lib/errors';
import type { GeneratedPaper, PaperQuestionEdit, PaperSectionSpec, SavedPaperSummary } from '@/lib/api/types';
import styles from './Generate.module.css';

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

/** The generator URL; `paper` opens a saved paper in the preview (#170) so it survives a reload. */
const generatorUrl = (course: string, paperId?: string) => {
  const params = new URLSearchParams();
  if (course) params.set('course', course);
  if (paperId) params.set('paper', paperId);
  const query = params.toString();
  return `/faculty/generate${query ? `?${query}` : ''}`;
};

const formatDate = (value: string | null) => {
  if (!value) return '';
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
};

const breadcrumbs = [
  { label: 'Dashboard', href: '/faculty/dashboard' },
  { label: 'Generate Paper' },
];

export default function QuestionPaperGenerator() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const courseSelectId = useId();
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
  const [pendingDelete, setPendingDelete] = useState<SavedPaperSummary | null>(null);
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

  const { data: courses = [], isLoading: coursesLoading, isError: coursesError, refetch: refetchCourses } = useQuery({
    queryKey: ['courses', 'faculty'],
    queryFn: ({ signal }) => coursesApi.list(signal),
    staleTime: 30_000,
  });

  // Only accept a course the faculty actually owns; auto-pick when there is exactly one.
  const effectiveCourse = courses.some(c => c.course_code === courseCode)
    ? courseCode
    : courses.length === 1 ? courses[0].course_code : '';
  const course = courses.find(c => c.course_code === effectiveCourse);
  const courseLabel = course ? `${course.course_code}: ${course.course_name}` : '';

  // Topics of the approved curriculum, grouped by module; values are topic ids (#166).
  const { data: curriculum, isLoading: topicsLoading, isError: topicsError } = useQuery({
    queryKey: ['curriculum', effectiveCourse],
    queryFn: () => coursesApi.getCurriculum(effectiveCourse),
    enabled: !!effectiveCourse,
    staleTime: 30_000,
  });

  // Papers this faculty generated for the course (#170), newest first.
  const {
    data: savedPapers = [], isLoading: papersLoading, isError: papersError, refetch: refetchPapers,
  } = useQuery({
    queryKey: ['papers', effectiveCourse],
    queryFn: ({ signal }) => paperApi.list(effectiveCourse, signal),
    enabled: !!effectiveCourse,
    staleTime: 30_000,
  });
  const refreshPapers = useCallback(
    () => queryClient.invalidateQueries({ queryKey: ['papers'] }),
    [queryClient],
  );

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
          setOpenError({ id: paperParam, message: getErrorMessage(e, 'Could not open this paper.') });
        }
      });
    return () => controller.abort();
  }, [paperParam, paper?.id]);

  const openPaper = (paperId: string) => router.push(generatorUrl(effectiveCourse, paperId));
  const closePreview = () => router.push(generatorUrl(paper?.courseCode || effectiveCourse));

  const topicOptions = useMemo(() => curriculumTopicOptions(curriculum), [curriculum]);
  const topicNameById = useMemo(() => new Map(topicOptions.map(o => [o.value, o.label])), [topicOptions]);
  const topicName = (id: string) => topicNameById.get(id) ?? id;

  // Selected topic ids; ignore stale ones that are not part of the current course's curriculum.
  const activeTopics = useMemo(
    () => selectedTopics.filter(t => topicNameById.has(t)),
    [selectedTopics, topicNameById],
  );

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
  if (!effectiveCourse) errors.push('Select a course.');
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

  const setDifficulty = (level: 'easy' | 'medium' | 'hard', value: string) => {
    setDifficultyDist(prev => ({ ...prev, [level]: clampInt(value, 0, 100) }));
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
      if (result.id) router.push(generatorUrl(effectiveCourse, result.id));
    } catch (e) {
      if (!controller.signal.aborted) setError(getErrorMessage(e, 'Failed to generate paper. Please try again.'));
    } finally {
      inFlight.current = false;
      abortRef.current = null;
      setGenerating(false);
    }
  }, [canGenerate, selectedBloom, activeTopics, topicMarks, sections, effectiveCourse, totalMarks, durationNum, difficultyDist, refreshPapers, router]);

  const cancelGenerate = () => {
    abortRef.current?.abort();
    showToast('Paper generation cancelled.', 'info');
  };

  const handleExport = useCallback(async (format: 'pdf' | 'latex') => {
    if (!paper || exporting) return;
    setExporting(format);
    try {
      const blob = await paperApi.export(paper, format);
      saveBlob(blob, `${paper.title || effectiveCourse || 'paper'}-question-paper.${format === 'pdf' ? 'pdf' : 'tex'}`);
    } catch (e) {
      showToast(getErrorMessage(e, 'Export failed. Please try again.'), 'error');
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
    } catch (e) {
      showToast(getErrorMessage(e, 'Could not save the question.'), 'error');
      throw e;
    }
  }, [paperId, refreshPapers, showToast]);

  const handleRegenerateQuestion = useCallback(async (sectionIndex: number, questionIndex: number) => {
    if (!paperId) return;
    try {
      setPaper(await paperApi.regenerateQuestion(paperId, sectionIndex, questionIndex));
      refreshPapers();
      showToast('Question replaced.', 'success');
    } catch (e) {
      showToast(getErrorMessage(e, 'Could not write a new question. Please try again.'), 'error');
      throw e;
    }
  }, [paperId, refreshPapers, showToast]);

  const confirmDelete = async () => {
    if (!pendingDelete || deleting) return;
    setDeleting(true);
    try {
      await paperApi.remove(pendingDelete.paper_id);
      if (paper?.id === pendingDelete.paper_id) setPaper(null);
      setPendingDelete(null);
      refreshPapers();
      showToast('Paper deleted.', 'success');
    } catch (e) {
      showToast(getErrorMessage(e, 'Could not delete the paper.'), 'error');
    } finally {
      setDeleting(false);
    }
  };

  const goBack = () => {
    if (typeof window !== 'undefined' && window.history.length > 1) router.back();
    else router.push('/faculty/dashboard');
  };

  if (paperParam) {
    const ready = paper?.id === paperParam;
    const failed = !ready && openError?.id === paperParam;
    return (
      <AppShell
        navRole="faculty"
        activeNavKey="generate"
        topBarVariant="breadcrumbBack"
        breadcrumbs={[...breadcrumbs, { label: 'Preview' }]}
        onBack={closePreview}
      >
        {ready ? (
          <div className={styles.previewLayout}>
            <PaperPreview
              courseTitle={courseLabel || paper.title}
              paper={paper}
              onExport={handleExport}
              exporting={exporting}
              onEditQuestion={handleEditQuestion}
              onRegenerateQuestion={handleRegenerateQuestion}
            />
          </div>
        ) : failed ? (
          <div className={styles.container}>
            <p className={styles.error} role="alert">
              {openError.message}{' '}
              <button type="button" className={styles.linkBtn} onClick={closePreview}>Back to the generator</button>
            </p>
          </div>
        ) : (
          <div className={styles.container}>
            <p className={styles.fieldHint} role="status">Opening paper…</p>
          </div>
        )}
      </AppShell>
    );
  }

  // ── Course field ────────────────────────────────────────────────
  let courseField: React.ReactNode;
  if (coursesLoading) {
    courseField = <p className={styles.fieldHint}>Loading your courses…</p>;
  } else if (coursesError) {
    courseField = (
      <p className={styles.fieldError} role="alert">
        Couldn&apos;t load your courses.{' '}
        <button type="button" className={styles.linkBtn} onClick={() => refetchCourses()}>Retry</button>
      </p>
    );
  } else if (courses.length === 0) {
    courseField = (
      <div className={styles.emptyBox}>
        You don&apos;t have any courses yet. <Link href="/faculty/dashboard" className={styles.inlineLink}>Create a course</Link> first.
      </div>
    );
  } else {
    courseField = (
      <select
        id={courseSelectId}
        className={styles.courseSelect}
        value={effectiveCourse}
        onChange={(e) => handleCourseChange(e.target.value)}
        aria-invalid={showErrors && !effectiveCourse ? true : undefined}
      >
        <option value="" disabled>Select a course…</option>
        {courses.map(c => (
          <option key={c.course_code} value={c.course_code}>{c.course_code}: {c.course_name}</option>
        ))}
      </select>
    );
  }

  const topicsEmptyState = topicsError ? (
    <span role="alert">Couldn&apos;t load topics for this course. Try again later.</span>
  ) : (
    <span>
      No approved curriculum yet for {effectiveCourse}.{' '}
      <Link href={`/faculty/course/${encodeURIComponent(effectiveCourse)}`} className={styles.inlineLink}>
        Upload and approve one on the course page
      </Link>{' '}
      (Curriculum tab) to pick topics. You can still generate a paper from all course materials.
    </span>
  );

  return (
    <AppShell
      navRole="faculty"
      activeNavKey="generate"
      topBarVariant="breadcrumbBack"
      breadcrumbs={breadcrumbs}
      onBack={goBack}
    >
      <div className={styles.container}>
        <header className={styles.header}>
          <div className={styles.titleBlock}>
            <h1 className={styles.pageTitle}>Question Paper Generator</h1>
            <p className={styles.pageSubtitle}>Configure the blueprint and let AI generate a paper from your course materials.</p>
          </div>
          {(paper?.id || savedPapers[0]) && (
            <button
              type="button"
              className={styles.linkBtn}
              onClick={() => openPaper(paper?.id || savedPapers[0].paper_id)}
            >
              View last generated paper
            </button>
          )}
        </header>

        <div className={styles.formLayout}>
          <div className={styles.configPanel}>
            <section className={styles.formSection}>
              <h2 className={styles.sectionTitle}>
                <Settings size={18} />
                Paper Configuration
              </h2>
              <div className={styles.fieldGridTwo}>
                <div className={styles.field}>
                  <label htmlFor={courseSelectId} className={styles.fieldLabel}>Course</label>
                  {courseField}
                </div>
                <div className={styles.field}>
                  <FormField
                    label="Duration (mins)"
                    type="number"
                    value={duration}
                    onChange={(e) => setDuration(e.target.value)}
                    min={LIMITS.durationMin}
                    max={LIMITS.durationMax}
                  />
                  {!durationValid && (
                    <p className={styles.fieldError}>Enter {LIMITS.durationMin}–{LIMITS.durationMax} minutes.</p>
                  )}
                </div>
              </div>

              {effectiveCourse && (
                <div className={styles.topicBlock}>
                  <MultiSelect
                    label="Topics (optional)"
                    options={topicOptions}
                    value={activeTopics}
                    onChange={setSelectedTopics}
                    placeholder="All topics in the course"
                    searchPlaceholder="Search topics or modules…"
                    noResultsText="No topics match your search"
                    itemNoun="topics"
                    loading={topicsLoading}
                    emptyState={topicsEmptyState}
                    hint="Leave empty to cover the whole course."
                  />

                  {activeTopics.length > 0 && (
                    <div className={styles.topicMarks}>
                      <div className={styles.topicMarksHeader}>
                        <span className={styles.fieldLabel}>Marks per topic (optional)</span>
                        <span
                          className={`${styles.allocation} ${allocated > totalMarks ? styles.allocationOver : allocated === totalMarks ? styles.allocationDone : ''}`}
                          aria-live="polite"
                        >
                          Allocated {allocated} / {totalMarks} marks
                        </span>
                      </div>
                      <ul className={styles.topicMarksList}>
                        {activeTopics.map(topic => (
                          <li key={topic} className={styles.topicMarksRow}>
                            <span className={styles.topicName} title={topicName(topic)}>{topicName(topic)}</span>
                            <input
                              type="number"
                              min={0}
                              max={LIMITS.totalMarksMax}
                              inputMode="numeric"
                              placeholder="Auto"
                              className={styles.sectionInput}
                              aria-label={`Marks for ${topicName(topic)}`}
                              value={topicMarks[topic] ?? ''}
                              onChange={(e) => {
                                const v = e.target.value;
                                setTopicMarks(prev => ({ ...prev, [topic]: v === '' ? '' : String(clampInt(v, 0, LIMITS.totalMarksMax)) }));
                              }}
                            />
                            <button
                              type="button"
                              className={styles.iconBtn}
                              onClick={() => removeTopic(topic)}
                              aria-label={`Remove ${topicName(topic)}`}
                            >
                              <X size={16} />
                            </button>
                          </li>
                        ))}
                      </ul>
                      {allocated > totalMarks && (
                        <p className={styles.fieldError}>Topic marks exceed the paper total by {allocated - totalMarks}.</p>
                      )}
                    </div>
                  )}
                </div>
              )}
            </section>

            <section className={styles.formSection}>
              <div className={styles.sectionHeader}>
                <h2 className={styles.sectionTitle}>Difficulty Distribution</h2>
                <span className={`${styles.allocation} ${difficultySum === 100 ? styles.allocationDone : styles.allocationOver}`} aria-live="polite">
                  Total {difficultySum}%
                </span>
              </div>
              <div className={styles.fieldGrid}>
                <FormField label="Easy %" type="number" value={difficultyDist.easy} onChange={(e) => setDifficulty('easy', e.target.value)} min="0" max="100" />
                <FormField label="Medium %" type="number" value={difficultyDist.medium} onChange={(e) => setDifficulty('medium', e.target.value)} min="0" max="100" />
                <FormField label="Hard %" type="number" value={difficultyDist.hard} onChange={(e) => setDifficulty('hard', e.target.value)} min="0" max="100" />
              </div>
              {difficultySum !== 100 && (
                <p className={styles.fieldError}>Easy, medium and hard must add up to 100%.</p>
              )}
            </section>

            <section className={styles.formSection}>
              <h2 className={styles.sectionTitle}>Bloom&apos;s Taxonomy Levels</h2>
              <div className={styles.bloomGrid}>
                {Object.entries(bloomLevels).map(([level, checked]) => (
                  <CheckboxCard
                    key={level}
                    label={level}
                    description={`Include ${level.toLowerCase()}-level questions`}
                    checked={checked}
                    onChange={() => toggleBloom(level)}
                    color="primary"
                  />
                ))}
              </div>
              {selectedBloom.length === 0 && (
                <p className={styles.fieldError}>Select at least one level.</p>
              )}
            </section>

            <section className={styles.formSection}>
              <div className={styles.sectionHeader}>
                <h2 className={styles.sectionTitle}><FileText size={18} /> Mark Allocation</h2>
                <button
                  type="button"
                  className={styles.addSectionBtn}
                  onClick={addSection}
                  disabled={sections.length >= LIMITS.sectionsMax}
                >
                  <Plus size={16} /> Add section
                </button>
              </div>
              <div className={styles.sectionsList}>
                {sections.length === 0 && (
                  <p className={styles.fieldHint}>No sections. Use &ldquo;Add section&rdquo; to build the paper.</p>
                )}
                {sections.map((section, index) => {
                  const title = sectionTitle(index);
                  return (
                    <RemovableSection key={section.id} title={title} onRemove={() => removeSection(section.id)}>
                      <div className={styles.sectionConfig}>
                        <label className={styles.sectionControl}>
                          Type
                          <select
                            className={styles.sectionSelect}
                            value={section.type}
                            onChange={(e) => updateSection(section.id, { type: e.target.value as QuestionType })}
                          >
                            <option value="mcq">MCQ</option>
                            <option value="short_answer">Short answer</option>
                            <option value="long_answer">Long answer</option>
                          </select>
                        </label>
                        <label className={styles.sectionControl}>
                          Questions
                          <input
                            type="number"
                            min="1"
                            max={LIMITS.perSectionMax}
                            className={styles.sectionInput}
                            value={section.questions}
                            onChange={(e) => updateSection(section.id, { questions: clampInt(e.target.value, 1, LIMITS.perSectionMax) })}
                          />
                        </label>
                        <label className={styles.sectionControl}>
                          Marks each
                          <input
                            type="number"
                            min="1"
                            max={LIMITS.marksPerQMax}
                            className={styles.sectionInput}
                            value={section.marksPerQ}
                            onChange={(e) => updateSection(section.id, { marksPerQ: clampInt(e.target.value, 1, LIMITS.marksPerQMax) })}
                          />
                        </label>
                        <span className={styles.sectionMeta}>{section.questions * section.marksPerQ} marks</span>
                      </div>
                    </RemovableSection>
                  );
                })}
              </div>
              {totalMarks > LIMITS.totalMarksMax && (
                <p className={styles.fieldError}>Total marks ({totalMarks}) exceed the {LIMITS.totalMarksMax}-mark limit.</p>
              )}
            </section>

            {showErrors && !canGenerate && (
              <ul className={styles.errorList} role="alert">
                {errors.map(msg => <li key={msg}>{msg}</li>)}
              </ul>
            )}

            <button
              type="button"
              className={styles.generateBtn}
              onClick={handleGenerate}
              disabled={generating || coursesLoading || courses.length === 0}
              aria-busy={generating}
            >
              {generating ? <Loader size={18} className={styles.spin} /> : <Wand2 size={18} />}
              {generating ? 'Generating...' : 'Generate Question Paper'}
            </button>
            {generating && (
              <div className={styles.progress} role="status" aria-live="polite">
                <span>
                  Writing {sections.length} section{sections.length === 1 ? '' : 's'}… {elapsed}s elapsed.
                  {elapsed >= 20 && ' Long papers can take a few minutes.'}
                </span>
                <button type="button" className={styles.linkBtn} onClick={cancelGenerate}>Cancel</button>
              </div>
            )}
            {error && <p className={styles.error} role="alert">{error}</p>}
          </div>

          <div className={styles.previewPanel}>
            <div className={styles.summaryCard}>
              <h3 className={styles.summaryTitle}>Paper Summary</h3>
              <div className={styles.summaryRow}>
                <span className={styles.summaryLabel}>Course</span>
                <span className={styles.summaryValue}>{courseLabel || '—'}</span>
              </div>
              <div className={styles.summaryRow}>
                <span className={styles.summaryLabel}>Duration</span>
                <span className={styles.summaryValue}>{durationValid ? `${durationNum} mins` : '—'}</span>
              </div>
              <div className={styles.summaryRow}>
                <span className={styles.summaryLabel}>Total Marks</span>
                <span className={styles.summaryValue}>{totalMarks}</span>
              </div>
              <div className={styles.summaryRow}>
                <span className={styles.summaryLabel}>Sections</span>
                <span className={styles.summaryValue}>{sections.length}</span>
              </div>
              <div className={styles.summaryRow}>
                <span className={styles.summaryLabel}>Topics</span>
                <span className={styles.summaryValue}>{activeTopics.length ? activeTopics.length : 'All'}</span>
              </div>
              <div className={styles.summaryRow}>
                <span className={styles.summaryLabel}>Difficulty</span>
                <span className={styles.summaryValue}>
                  {difficultyDist.easy}% easy / {difficultyDist.medium}% medium / {difficultyDist.hard}% hard
                </span>
              </div>
              <div className={styles.summaryDivider}></div>
              <div className={styles.summaryRow}>
                <span className={styles.summaryLabel}>Bloom Levels</span>
                <div className={styles.bloomPills}>
                  {selectedBloom.length === 0
                    ? <span className={styles.summaryValue}>None</span>
                    : selectedBloom.map(level => <BloomPill key={level} tier={level} />)}
                </div>
              </div>
            </div>

            {effectiveCourse && (
              <div className={styles.summaryCard}>
                <h3 className={styles.summaryTitle}>Saved Papers</h3>
                {papersLoading ? (
                  <p className={styles.fieldHint} role="status">Loading saved papers…</p>
                ) : papersError ? (
                  <p className={styles.fieldError} role="alert">
                    Couldn&apos;t load saved papers.{' '}
                    <button type="button" className={styles.linkBtn} onClick={() => refetchPapers()}>Retry</button>
                  </p>
                ) : savedPapers.length === 0 ? (
                  <p className={styles.fieldHint}>Papers you generate for {effectiveCourse} are saved here.</p>
                ) : (
                  <ul className={styles.savedList}>
                    {savedPapers.map(p => (
                      <li key={p.paper_id} className={styles.savedRow}>
                        <button
                          type="button"
                          className={styles.savedOpen}
                          onClick={() => openPaper(p.paper_id)}
                          title={`Open ${p.title}`}
                        >
                          <span className={styles.savedTitle}>{p.title}</span>
                          <span className={styles.savedMeta}>
                            {formatDate(p.created_at)} · {p.total_marks} marks · {p.question_count} questions
                          </span>
                        </button>
                        <button
                          type="button"
                          className={styles.iconBtn}
                          onClick={() => setPendingDelete(p)}
                          aria-label={`Delete paper ${p.title} from ${formatDate(p.created_at)}`}
                        >
                          <Trash2 size={16} />
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </div>
        </div>
      </div>

      <Modal
        isOpen={pendingDelete !== null}
        onClose={() => setPendingDelete(null)}
        title="Delete paper"
        busy={deleting}
        footer={
          <>
            <button type="button" className={styles.modalCancel} onClick={() => setPendingDelete(null)} disabled={deleting}>
              Cancel
            </button>
            <button type="button" className={styles.modalConfirm} onClick={confirmDelete} disabled={deleting}>
              {deleting ? 'Deleting...' : 'Delete'}
            </button>
          </>
        }
      >
        <p className={styles.modalText}>
          Delete the paper &ldquo;{pendingDelete?.title}&rdquo; from {formatDate(pendingDelete?.created_at ?? null)}?
          Its edits are lost and this can&apos;t be undone.
        </p>
      </Modal>
    </AppShell>
  );
}
