import axios from 'axios';
import type { AnswerEdit, SavedAnswer, SavedAnswers, TestAnswer } from './api/types';

/** Save this long after the last change, but don't put it off for longer than MAX_WAIT_MS while someone types. */
const WAIT_MS = 1000;
const MAX_WAIT_MS = 5000;
const RETRY_MS = [2000, 4000, 8000, 15_000];

/** An answer with the version it is based on, and the tab (`writer`) and save (`seq`) it comes from. */
type Kept = SavedAnswer & { writer: string; seq: number };
type State = 'saved' | 'saving' | 'failed';
export interface SaverView {
  answers: Record<string, TestAnswer>;
  /** What is stored instead, when another tab has saved something newer. */
  conflicts: Record<string, SavedAnswer>;
  state: State;
}

const EMPTY: Kept = { text: '', choice: null, flagged: false, rev: 0, writer: '', seq: 0 };
const same = (a: TestAnswer, b: TestAnswer) => a.text === b.text && a.choice === b.choice && a.flagged === b.flagged;
const copyKey = (scriptId: string) => `test-answers:${scriptId}`;

/** crypto.randomUUID isn't there over plain http, as on a college network. */
const newWriter = () => Array.from({ length: 3 }, () => Math.random().toString(36).slice(2, 10)).join('');

/**
 * Keeps the answers of a module test (#213). Every change goes into a copy in this browser at once and to the
 * server a second later, one save at a time. The copy is only removed when the server has the answer, so
 * a lost connection, a reload or a crash loses nothing. The server refuses an answer that isn't based on what
 * it has; the student then picks one of the two. Not React state, so that a save sees the latest text.
 */
export class AnswerSaver {
  private readonly writer = newWriter();
  private answers: Record<string, Kept> = {};
  private conflicts: Record<string, SavedAnswer> = {};
  private unsaved = new Set<string>();
  private spent: Record<string, number> = {};
  private spentSaved: Record<string, number> = {};
  private seq = 0;
  private state: State = 'saved';
  private view: SaverView;
  private listeners = new Set<() => void>();
  private timer: ReturnType<typeof setTimeout> | null = null;
  private waitingSince = 0;
  private failures = 0;
  private running: Promise<void> | null = null;
  private stopped = false;

  constructor(
    private readonly scriptId: string,
    saved: Record<string, SavedAnswer>,
    private readonly send: (edits: AnswerEdit[]) => Promise<{ saved: SavedAnswers }>,
    /** The test was handed in, here or in another tab. */
    private readonly onClosed: () => void,
  ) {
    for (const [id, answer] of Object.entries(saved)) this.answers[id] = { ...answer, writer: this.writer, seq: 0 };
    // Left behind by an earlier visit that couldn't save. It keeps its tab and count, in case the save did arrive.
    for (const [id, copy] of Object.entries(this.readCopy())) {
      if (same(copy, this.answers[id] ?? EMPTY)) continue;
      this.answers[id] = copy;
      this.unsaved.add(id);
    }
    if (this.unsaved.size) this.state = 'saving';
    this.view = this.makeView();
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  get = () => this.view;

  /** Listen to the browser, and save what an earlier visit left. */
  start() {
    this.stopped = false;
    const now = () => { this.failures = 0; void this.flush(); };
    const hidden = () => { if (document.hidden) void this.flush(); };
    window.addEventListener('online', now);
    document.addEventListener('visibilitychange', hidden);
    if (this.unsaved.size) void this.flush();
    return () => {
      window.removeEventListener('online', now);
      document.removeEventListener('visibilitychange', hidden);
      void this.flush();
      this.stopped = true;
      if (this.timer) clearTimeout(this.timer);
    };
  }

  change(id: string, patch: Partial<TestAnswer>) {
    const before = this.answers[id] ?? EMPTY;
    // An answer from an earlier visit goes on under its own name until the server has said what it has.
    const writer = this.unsaved.has(id) ? before.writer : this.writer;
    this.seq = Math.max(this.seq, before.seq) + 1;
    this.answers[id] = { ...before, ...patch, writer, seq: this.seq };
    this.unsaved.add(id);
    this.writeCopy([id]);
    this.show(this.failures ? 'failed' : 'saving');
    this.schedule();
  }

  /** Time spent on a question. Goes along with the next save. */
  addTime(id: string, ms: number) {
    this.spent[id] = (this.spent[id] ?? 0) + ms;
  }

  /** Two versions of an answer: keep the one here, or take the newer one. */
  resolve(id: string, keep: 'mine' | 'newer') {
    const newer = this.conflicts[id];
    if (!newer) return;
    delete this.conflicts[id];
    this.seq += 1;
    this.answers[id] = { ...(keep === 'mine' ? this.answers[id] : newer), rev: newer.rev, writer: this.writer, seq: this.seq };
    if (keep === 'newer') this.unsaved.delete(id);
    this.writeCopy([id]);
    this.show(this.unsaved.size ? 'saving' : 'saved');
    void this.flush();
  }

  /** Everything the server doesn't have yet. */
  pending(): AnswerEdit[] {
    const ids = new Set([...this.unsaved, ...Object.keys(this.spent).filter(id => this.spent[id] !== this.spentSaved[id])]);
    return [...ids].filter(id => !this.conflicts[id]).map(id => {
      const { text, choice, flagged, rev, writer, seq } = this.answers[id] ?? { ...EMPTY, writer: this.writer };
      return { question_id: id, text, choice, flagged, base_rev: rev, writer, seq, ms: Math.round(this.spent[id] ?? 0) };
    });
  }

  /** Save now. One at a time: a second call waits, and then saves what came in between. */
  async flush(): Promise<void> {
    if (this.running) {
      await this.running;
      if (!this.unsaved.size || this.state === 'failed') return;
    }
    if (this.running) return this.running;
    this.running = this.save().finally(() => { this.running = null; });
    return this.running;
  }

  /** The server's reply to `sent`. */
  accept(sent: AnswerEdit[], saved: SavedAnswers) {
    for (const edit of sent) {
      const id = edit.question_id;
      const reply = saved[id];
      this.spentSaved[id] = edit.ms;
      const now = this.answers[id];
      if (!now) continue;
      if (!reply) {
        this.unsaved.delete(id); // the question was cancelled meanwhile
      } else if (reply.newer) {
        if (this.unsaved.has(id)) this.conflicts[id] = reply.newer;
        else this.answers[id] = { ...now, ...reply.newer }; // only looked at here, so there is nothing to choose
      } else {
        if (same(now, edit)) this.unsaved.delete(id);
        // From here on it is this tab's answer, based on what is stored.
        this.answers[id] = { ...now, rev: reply.rev, writer: this.writer };
      }
    }
    this.writeCopy(sent.map(e => e.question_id));
  }

  /** Show what `accept` changed. */
  refresh() {
    this.show(this.unsaved.size ? 'saving' : 'saved');
  }

  /** The test is handed in: nothing is left to keep. */
  clear() {
    this.stopped = true;
    this.unsaved.clear();
    if (this.timer) clearTimeout(this.timer);
    try { localStorage.removeItem(copyKey(this.scriptId)); } catch { /* nothing was kept */ }
  }

  private async save() {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    this.waitingSince = 0;
    const sent = this.pending();
    if (!sent.length || this.stopped) return;
    try {
      this.accept(sent, (await this.send(sent)).saved);
      this.failures = 0;
      const more = [...this.unsaved].some(id => !this.conflicts[id]);
      this.show(more ? 'saving' : 'saved');
      if (more) this.schedule();
    } catch (err) {
      if (axios.isAxiosError(err) && err.response?.status === 409) {
        this.clear();
        this.onClosed();
        return;
      }
      this.show(this.unsaved.size ? 'failed' : this.state);
      this.failures += 1;
      this.schedule(RETRY_MS[Math.min(this.failures, RETRY_MS.length) - 1]);
    }
  }

  private schedule(delay?: number) {
    if (this.stopped) return;
    const now = Date.now();
    this.waitingSince ||= now;
    if (this.timer) clearTimeout(this.timer);
    const wait = delay ?? (this.failures ? RETRY_MS[0] : Math.min(WAIT_MS, Math.max(0, this.waitingSince + MAX_WAIT_MS - now)));
    this.timer = setTimeout(() => void this.flush(), wait);
  }

  private makeView(): SaverView {
    return { answers: { ...this.answers }, conflicts: { ...this.conflicts }, state: this.state };
  }

  private show(state: State) {
    this.state = state;
    this.view = this.makeView();
    this.listeners.forEach(l => l());
  }

  private readCopy(): Record<string, Kept> {
    try { return JSON.parse(localStorage.getItem(copyKey(this.scriptId)) || '{}') ?? {}; } catch { return {}; }
  }

  /** Only these questions: another tab may keep others in the same place. */
  private writeCopy(ids: string[]) {
    const copy = this.readCopy();
    for (const id of ids) {
      if (this.unsaved.has(id)) copy[id] = this.answers[id];
      else delete copy[id];
    }
    try {
      if (Object.keys(copy).length) localStorage.setItem(copyKey(this.scriptId), JSON.stringify(copy));
      else localStorage.removeItem(copyKey(this.scriptId));
    } catch { /* storage is full or switched off: the server still gets every save */ }
  }
}
