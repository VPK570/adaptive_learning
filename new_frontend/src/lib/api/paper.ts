import axios from 'axios';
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

/** Paper generation runs one LLM call per section; the default 60s client timeout is too short. */
export const PAPER_GENERATE_TIMEOUT_MS = 300_000;

/**
 * With `responseType: 'blob'` an error body arrives as a Blob, so `detail` is
 * unreadable. Parse it back into JSON so getErrorMessage() can show it.
 */
async function decodeBlobError(err: unknown): Promise<never> {
  if (axios.isAxiosError(err) && err.response?.data instanceof Blob) {
    try {
      const text = await err.response.data.text();
      err.response.data = JSON.parse(text);
    } catch {
      err.response.data = {};
    }
  }
  throw err;
}

/** Trigger a browser download for a Blob in a way Firefox and Safari honour. */
export function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.rel = 'noopener';
  link.style.display = 'none';
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export const paperApi = {
  generate: async (data: PaperRequest, signal?: AbortSignal): Promise<GeneratedPaper> => {
    const raw = await api
      .post<RawPaper>('/generate-paper', data, { timeout: PAPER_GENERATE_TIMEOUT_MS, signal })
      .then(r => r.data);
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
    const response = await api
      .post('/export-paper', payload, { responseType: 'blob', timeout: 120_000 })
      .catch(decodeBlobError);
    return response.data as Blob;
  },
};
