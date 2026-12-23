import type { ChatMessage, StructuredTopic } from '@/lib/api/types';

/** Client-side state carried on top of the API message shape. */
export type Msg = ChatMessage & {
  /** Uploaded image ids of a question (`images` holds the signed display URLs); reused on Regenerate. */
  imageIds?: string[];
  /** Persisted on the server (has a real id that feedback/regenerate can use). */
  saved?: boolean;
  /** The student pressed Stop; the partial answer is shown but was not saved. */
  stopped?: boolean;
  /** Streaming failed; shown inline with a Retry button. */
  error?: string;
  /** Why it failed, when the server or socket said so. */
  errorCode?: string;
};

export type LoadError = { kind: 'not-found' | 'forbidden' | 'other'; message: string };

export type Attachment = { id: string; sessionId: string; url: string; signedUrl: string | null; name: string };

/** A course document as the side panel lists it. */
export type Material = { name: string; file_url?: string };

export type TopicGroup = { key: string; label: string; topics: StructuredTopic[] };
