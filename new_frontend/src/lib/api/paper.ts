import { api } from './client';
import type { PaperRequest, GeneratedPaper, PaperQuestion } from './types';

type RawPaperQuestion = {
  question: string;
  marks: number;
  taxonomy: string;
};

type RawPaper = {
  course_code: string;
  total_marks: number;
  difficulty: string;
  sections: Record<string, RawPaperQuestion[]>;
};

const SECTION_LABELS: Record<string, string> = {
  mcq: 'Multiple Choice Questions',
  short_answer: 'Short Answer Questions',
  long_answer: 'Long Answer Questions',
};

export const paperApi = {
  generate: async (data: PaperRequest): Promise<GeneratedPaper> => {
    const raw = await api.post<RawPaper>('/generate-paper', data).then(r => r.data);
    const sections = Object.entries(raw.sections || {})
      .map(([key, questions]) => ({
        label: SECTION_LABELS[key] || key,
        instructions: '',
        questions: (questions || []).map((q, i): PaperQuestion => ({
          number: i + 1,
          text: q.question,
          marks: q.marks,
          bloom: q.taxonomy ? [q.taxonomy] : [],
        })),
      }))
      .filter(section => section.questions.length > 0);

    return {
      title: raw.course_code,
      subtitle: 'Generated Question Paper',
      durationMins: 0,
      totalMarks: raw.total_marks,
      sections,
    };
  },
};
