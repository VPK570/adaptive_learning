import type { PDFDocumentLoadingTask, PDFDocumentProxy, PDFWorker } from 'pdfjs-dist';
import { api } from './api/client';
import { useAuthStore } from './store/authStore';

const ASSETS = '/pdfjs/'; // filled by scripts/copy-pdfjs.mjs

/** PDF.js is large and needs a browser, so it is loaded when the first document is opened. The legacy build also runs on older phones. */
export async function pdfjs() {
  const lib = await import('pdfjs-dist/legacy/build/pdf.mjs');
  lib.GlobalWorkerOptions.workerSrc = `${ASSETS}pdf.worker.min.mjs`;
  return lib;
}

export type { PDFDocumentProxy };

/** The background thread that reads PDFs. Several documents share one; whoever makes it destroys it. */
export async function newPdfWorker(): Promise<PDFWorker> {
  return new (await pdfjs()).PDFWorker();
}

/** Opens a course PDF. It is downloaded in parts, as pages need them. */
export async function openPdf(url: string, worker: PDFWorker): Promise<PDFDocumentLoadingTask> {
  const { getDocument } = await pdfjs();
  return getDocument({
    url,
    worker,
    httpHeaders: { Authorization: `Bearer ${useAuthStore.getState().token}` },
    disableStream: true,
    disableAutoFetch: true,
    cMapUrl: `${ASSETS}cmaps/`,
    standardFontDataUrl: `${ASSETS}standard_fonts/`,
    wasmUrl: `${ASSETS}decoders/`,
    useWasm: false,
  });
}

/** What to tell the student when a document or page didn't load. */
export function pdfErrorMessage(err: unknown): string {
  const status = (err as { status?: number } | null)?.status;
  // PDF.js makes its own requests. Ours signs the student out properly when the session has ended.
  if (status === 401) void api.get('/users/me').catch(() => {});
  if (status === 403) return 'You’re not enrolled in this course.';
  if (status === 404) return 'This document is no longer available.';
  return 'Couldn’t load this document. Check your connection and try again.';
}
