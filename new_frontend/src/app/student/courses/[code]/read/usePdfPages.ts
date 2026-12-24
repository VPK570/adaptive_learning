import { useCallback, useEffect, useState } from 'react';
import type { PDFDocumentLoadingTask, PDFWorker } from 'pdfjs-dist';
import { newPdfWorker, openPdf, pdfErrorMessage, type PDFDocumentProxy } from '@/lib/pdf';

/** What to read: pages `first` to `last` of a document; to its end when `last` is left out. */
export type Part = { document: string; file_url: string; first: number; last?: number };

export type ReaderPage = { key: string; document: string; file_url: string; number: number; pdf: PDFDocumentProxy };

type Loaded = {
  parts: Part[];
  attempt: number;
  pages?: ReaderPage[];
  /** Size of the first page, which stands in for the others until they are on screen. */
  size?: { width: number; height: number };
  error?: string;
};

/** Opens the documents of `parts` and lists their pages in reading order. Pass a stable array. */
export function usePdfPages(parts: Part[] | undefined) {
  const [attempt, setAttempt] = useState(0);
  const [loaded, setLoaded] = useState<Loaded | null>(null);

  useEffect(() => {
    if (!parts?.length) return;
    let cancelled = false;
    const tasks: PDFDocumentLoadingTask[] = [];
    let worker: PDFWorker | undefined;
    const load = async () => {
      const shared = await newPdfWorker();
      if (cancelled) {
        shared.destroy();
        return {};
      }
      worker = shared;
      const urls = [...new Set(parts.map(p => p.file_url))];
      const pdfs = new Map(await Promise.all(urls.map(async url => {
        const task = await openPdf(url, shared);
        tasks.push(task);
        if (cancelled) void task.destroy();
        return [url, await task.promise] as const;
      })));
      const pages = parts.flatMap(({ document, file_url, first, last }, part) => {
        const pdf = pdfs.get(file_url)!;
        const end = Math.min(last ?? pdf.numPages, pdf.numPages);
        return Array.from({ length: Math.max(0, end - first + 1) }, (_, i) => (
          { key: `${part}-${first + i}`, document, file_url, number: first + i, pdf }));
      });
      if (!pages.length) return { pages };
      const { width, height } = (await pages[0].pdf.getPage(pages[0].number)).getViewport({ scale: 1 });
      return { pages, size: { width, height } };
    };
    load().then(
      result => { if (!cancelled) setLoaded({ parts, attempt, ...result }); },
      err => { if (!cancelled) setLoaded({ parts, attempt, error: pdfErrorMessage(err) }); },
    );
    return () => {
      cancelled = true;
      void Promise.allSettled(tasks.map(task => task.destroy())).then(() => worker?.destroy());
    };
  }, [parts, attempt]);

  const retry = useCallback(() => setAttempt(n => n + 1), []);
  // The result of an earlier request is about closed documents.
  const current = loaded && loaded.parts === parts && loaded.attempt === attempt ? loaded : null;
  return { pages: current?.pages, size: current?.size, error: current?.error, retry };
}
