import { api } from './client';
import type { PaperRequest, GeneratedPaper, PaperQuestion } from './types';

type RawPaperQuestion = {
  question: string;
  marks: number;
  taxonomy: string;
  options?: string[];
  answer?: string;
};

type RawPaperSection = {
  name: string;
  question_type: string;
  questions: RawPaperQuestion[];
};

type RawPaper = {
  course_code: string;
  total_marks: number;
  duration_mins?: number;
  difficulty: string;
  sections: RawPaperSection[];
};

const SECTION_LABELS: Record<string, string> = {
  mcq: 'Multiple Choice Questions',
  short_answer: 'Short Answer Questions',
  long_answer: 'Long Answer Questions',
};

export const paperApi = {
  generate: async (data: PaperRequest): Promise<GeneratedPaper> => {
    const raw = await api.post<RawPaper>('/generate-paper', data).then(r => r.data);
    const sections = (raw.sections || []).map((section) => ({
      label: section.name || SECTION_LABELS[section.question_type] || section.question_type,
      instructions: SECTION_LABELS[section.question_type] || '',
      questions: (section.questions || []).map((q, i): PaperQuestion => ({
        number: i + 1,
        text: q.question,
        marks: q.marks,
        bloom: q.taxonomy ? [q.taxonomy] : [],
        options: q.options || [],
        answer: q.answer || '',
      })),
    }));

    return {
      title: raw.course_code,
      subtitle: 'Generated Question Paper',
      durationMins: raw.duration_mins || 0,
      totalMarks: raw.total_marks,
      sections,
    };
  },

  export: async (paper: GeneratedPaper, format: 'pdf' | 'latex'): Promise<Blob> => {
    const payload = {
      format,
      paper: {
        course_code: paper.title,
        total_marks: paper.totalMarks,
        duration_mins: paper.durationMins,
        sections: paper.sections.map(section => ({
          name: section.label,
          questions: section.questions.map(q => ({
            question: q.text,
            marks: q.marks,
            taxonomy: q.bloom[0] || '',
            options: q.options || [],
            answer: q.answer || '',
          })),
        })),
      },
    };
    const response = await api.post('/export-paper', payload, { responseType: 'blob' });
    return response.data as Blob;
  },
};
