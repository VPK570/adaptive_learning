import type { ChatMessage, Passage } from '@/lib/api/types';
import type { Msg } from './chatTypes';

function parseUserContent(content: string): { text: string; images: string[]; passage?: Passage } {
  try {
    const p = JSON.parse(content);
    if (p && typeof p === 'object' && typeof p.text === 'string') {
      return { text: p.text, images: Array.isArray(p.images) ? p.images : [], passage: p.passage?.text ? p.passage : undefined };
    }
  } catch {}
  return { text: content, images: [] };
}

export function historyMessages(history: ChatMessage[]): Msg[] {
  return (Array.isArray(history) ? history : []).map((h, i) => {
    const user = h.role === 'user' ? parseUserContent(h.content || '') : null;
    return {
      id: h.id ?? i + 1,
      role: h.role,
      text: user ? user.text : (h.content || h.text || ''),
      // Only server-signed URLs; legacy images without an ownership record are not shown.
      images: user ? (h.image_urls || []) : undefined,
      imageIds: user ? user.images : undefined,
      passage: user?.passage,
      // Same shape as a streamed answer's: the title is what citations are matched against.
      sources: user ? undefined : h.sources?.map(s => ({ ...s, file: s.source_title || s.file })),
      ...(user ? {} : {
        verified: h.verified ?? undefined,
        verificationReason: h.verification_reason || undefined,
        redacted: h.redacted || undefined,
        stopped: h.stopped || undefined,
      }),
      helpful: h.helpful ?? null,
      saved: h.id != null,
    };
  });
}

/** Ticks that narrow the search. None and all both mean "everything", so neither is sent. */
export function narrowing(selected: string[], total: number): string[] {
  return selected.length === total ? [] : selected;
}
