"use client";

import React, { useState, useCallback } from 'react';
import { useRouter } from 'next/navigation';
import { Wand2, Settings, FileText, Loader } from 'lucide-react';
import AppShell from '@/app/components/AppShell';
import FormField from '@/app/components/FormField';
import CheckboxCard from '@/app/components/CheckboxCard';
import RemovableSection from '@/app/components/RemovableSection';
import dynamic from 'next/dynamic';
const PaperPreview = dynamic(() => import('@/app/components/PaperPreview'), { ssr: false });
import BloomPill from '@/app/components/BloomPill';
import { paperApi } from '@/lib/api/paper';
import type { GeneratedPaper, PaperSectionSpec } from '@/lib/api/types';
import styles from './Generate.module.css';

const BLOOM_LEVEL_MAP: Record<string, number> = {
  Remember: 1, Understand: 2, Apply: 3,
  Analyze: 4, Evaluate: 5, Create: 6,
};

const defaultSections = [
  { id: 'sec-1', title: 'Section A', type: 'mcq' as const, questions: 10, marksPerQ: 2 },
  { id: 'sec-2', title: 'Section B', type: 'short_answer' as const, questions: 6, marksPerQ: 5 },
  { id: 'sec-3', title: 'Section C', type: 'long_answer' as const, questions: 5, marksPerQ: 10 },
];

const breadcrumbs = [
  { label: 'Dashboard', href: '/faculty/dashboard' },
  { label: 'Generate Paper' },
];

export default function QuestionPaperGenerator() {
  const router = useRouter();
  const [step, setStep] = useState('configure');
  const [courseName, setCourseName] = useState('CS401: Advanced Data Structures');
  const [duration, setDuration] = useState('180');
  const [topicsInput, setTopicsInput] = useState('');
  const [topicWeightsInput, setTopicWeightsInput] = useState('');
  const [difficultyDist, setDifficultyDist] = useState({ easy: 30, medium: 50, hard: 20 });
  const [bloomLevels, setBloomLevels] = useState({
    Remember: true, Understand: true, Apply: true,
    Analyze: false, Evaluate: false, Create: false,
  });
  const [sections, setSections] = useState(defaultSections);
  const [paper, setPaper] = useState<GeneratedPaper | null>(null);
  const [generating, setGenerating] = useState(false);
  const [exporting, setExporting] = useState('');
  const [error, setError] = useState('');

  const totalMarks = sections.reduce((sum, section) => sum + section.questions * section.marksPerQ, 0);

  const toggleBloom = (level: string) => {
    setBloomLevels(prev => ({ ...prev, [level]: !prev[level] }));
  };

  const removeSection = (id: string) => {
    setSections(prev => prev.filter(s => s.id !== id));
  };

  const updateSection = (id: string, patch: Partial<typeof defaultSections[number]>) => {
    setSections(prev => prev.map(s => s.id === id ? { ...s, ...patch } : s));
  };

  const setDifficulty = (level: 'easy' | 'medium' | 'hard', value: string) => {
    setDifficultyDist(prev => ({ ...prev, [level]: Math.max(0, Math.min(100, parseInt(value) || 0)) }));
  };

  const handleGenerate = useCallback(async () => {
    setGenerating(true);
    setError('');
    try {
      const selectedLevels = Object.entries(bloomLevels)
        .filter(([, v]) => v)
        .map(([level]) => BLOOM_LEVEL_MAP[level])
        .filter((v): v is number => v !== undefined);
      const topics = topicsInput.split(',').map(t => t.trim()).filter(Boolean);
      const topicEntries: [string, number][] = [];
      for (const part of topicWeightsInput.split(',')) {
        const [topic, marks] = part.split(':');
        const weight = parseInt(marks) || 0;
        if (topic?.trim() && weight > 0) topicEntries.push([topic.trim(), weight]);
      }
      const topicDistribution = Object.fromEntries(topicEntries);
      const blueprint: PaperSectionSpec[] = sections.map(section => ({
        name: section.title,
        question_type: section.type,
        count: section.questions,
        marks_per_question: section.marksPerQ,
      }));
      const result = await paperApi.generate({
        course_code: courseName.split(':')[0].trim(),
        total_marks: totalMarks,
        duration_mins: parseInt(duration) || 180,
        difficulty: 'Mixed',
        topics,
        topic_distribution: topicDistribution,
        difficulty_distribution: difficultyDist,
        sections: blueprint,
        bloom_levels: selectedLevels.length > 0 ? selectedLevels : undefined,
      });
      setPaper(result);
      setStep('preview');
    } catch (e: any) {
      setError(e?.response?.data?.detail || e?.message || 'Failed to generate paper');
    } finally {
      setGenerating(false);
    }
  }, [courseName, duration, totalMarks, topicsInput, topicWeightsInput, difficultyDist, sections, bloomLevels]);

  const handleExport = useCallback(async (format: 'pdf' | 'latex') => {
    if (!paper) return;
    setExporting(format);
    try {
      const blob = await paperApi.export(paper, format);
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `${courseName.split(':')[0].trim()}-question-paper.${format === 'pdf' ? 'pdf' : 'tex'}`;
      link.click();
      URL.revokeObjectURL(url);
    } catch (e: any) {
      setError(e?.response?.data?.detail || 'Export failed');
    } finally {
      setExporting('');
    }
  }, [paper, courseName]);

  if (step === 'preview' && paper) {
    return (
      <AppShell
        navRole="faculty"
        activeNavKey="courses"
        topBarVariant="breadcrumbBack"
        breadcrumbs={[...breadcrumbs, { label: 'Preview' }]}
        onBack={() => setStep('configure')}
      >
        <div className={styles.previewLayout}>
          <PaperPreview
            courseTitle={courseName}
            paper={paper}
            onExport={handleExport}
            exporting={exporting}
          />
        </div>
      </AppShell>
    );
  }

  return (
    <AppShell
      navRole="faculty"
      activeNavKey="courses"
      topBarVariant="breadcrumbBack"
      breadcrumbs={breadcrumbs}
      onBack={() => router.back()}
    >
      <div className={styles.container}>
        <header className={styles.header}>
          <div className={styles.titleBlock}>
            <h1 className={styles.pageTitle}>Question Paper Generator</h1>
            <p className={styles.pageSubtitle}>Configure the blueprint and let AI generate a paper from your course materials.</p>
          </div>
        </header>

        <div className={styles.formLayout}>
          <div className={styles.configPanel}>
            <section className={styles.formSection}>
              <h2 className={styles.sectionTitle}>
                <Settings size={18} />
                Paper Configuration
              </h2>
              <div className={styles.fieldGrid}>
                <FormField label="Course" value={courseName} onChange={(e) => setCourseName(e.target.value)} />
                <FormField label="Duration (mins)" type="number" value={duration} onChange={(e) => setDuration(e.target.value)} min="30" max="360" />
                <FormField label="Topics (comma separated)" value={topicsInput} onChange={(e) => setTopicsInput(e.target.value)} placeholder="Counters, Flip-flops" />
              </div>
              <FormField label="Topic marks distribution (Topic: marks, ...)" value={topicWeightsInput} onChange={(e) => setTopicWeightsInput(e.target.value)} placeholder="Counters: 40, Flip-flops: 60" />
            </section>

            <section className={styles.formSection}>
              <h2 className={styles.sectionTitle}>Difficulty Distribution</h2>
              <div className={styles.fieldGrid}>
                <FormField label="Easy %" type="number" value={difficultyDist.easy} onChange={(e) => setDifficulty('easy', e.target.value)} min="0" max="100" />
                <FormField label="Medium %" type="number" value={difficultyDist.medium} onChange={(e) => setDifficulty('medium', e.target.value)} min="0" max="100" />
                <FormField label="Hard %" type="number" value={difficultyDist.hard} onChange={(e) => setDifficulty('hard', e.target.value)} min="0" max="100" />
              </div>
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
            </section>

            <section className={styles.formSection}>
              <div className={styles.sectionHeader}>
                <h2 className={styles.sectionTitle}><FileText size={18} /> Mark Allocation</h2>
              </div>
              <div className={styles.sectionsList}>
                {sections.map(section => (
                  <RemovableSection key={section.id} title={section.title} onRemove={() => removeSection(section.id)}>
                    <div className={styles.sectionConfig}>
                      <select
                        aria-label={`${section.title} question type`}
                        className={styles.sectionSelect}
                        value={section.type}
                        onChange={(e) => updateSection(section.id, { type: e.target.value as typeof section.type })}
                      >
                        <option value="mcq">MCQ</option>
                        <option value="short_answer">Short answer</option>
                        <option value="long_answer">Long answer</option>
                      </select>
                      <label className={styles.sectionControl}>
                        Questions
                        <input
                          type="number"
                          min="1"
                          max="50"
                          className={styles.sectionInput}
                          value={section.questions}
                          onChange={(e) => updateSection(section.id, { questions: Math.max(1, parseInt(e.target.value) || 1) })}
                        />
                      </label>
                      <label className={styles.sectionControl}>
                        Marks each
                        <input
                          type="number"
                          min="1"
                          max="50"
                          className={styles.sectionInput}
                          value={section.marksPerQ}
                          onChange={(e) => updateSection(section.id, { marksPerQ: Math.max(1, parseInt(e.target.value) || 1) })}
                        />
                      </label>
                      <span className={styles.sectionMeta}>{section.questions * section.marksPerQ} marks</span>
                    </div>
                  </RemovableSection>
                ))}
              </div>
            </section>

            <button className={styles.generateBtn} onClick={handleGenerate} disabled={generating || sections.length === 0}>
              {generating ? <Loader size={18} className={styles.spin} /> : <Wand2 size={18} />}
              {generating ? 'Generating...' : 'Generate Question Paper'}
            </button>
            {error && <p className={styles.error}>{error}</p>}
          </div>

          <div className={styles.previewPanel}>
            <div className={styles.summaryCard}>
              <h3 className={styles.summaryTitle}>Paper Summary</h3>
              <div className={styles.summaryRow}>
                <span className={styles.summaryLabel}>Course</span>
                <span className={styles.summaryValue}>{courseName}</span>
              </div>
              <div className={styles.summaryRow}>
                <span className={styles.summaryLabel}>Duration</span>
                <span className={styles.summaryValue}>{duration} mins</span>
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
                <span className={styles.summaryLabel}>Difficulty</span>
                <span className={styles.summaryValue}>
                  {difficultyDist.easy}% easy / {difficultyDist.medium}% medium / {difficultyDist.hard}% hard
                </span>
              </div>
              <div className={styles.summaryDivider}></div>
              <div className={styles.summaryRow}>
                <span className={styles.summaryLabel}>Bloom Levels</span>
                <div className={styles.bloomPills}>
                  {Object.entries(bloomLevels).filter(([, v]) => v).map(([level]) => (
                    <BloomPill key={level} tier={level} />
                  ))}
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </AppShell>
  );
}
