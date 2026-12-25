"use client";

import React, { useEffect, useMemo, useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { ArrowDown, ArrowUp, Eye, Plus, Trash2 } from 'lucide-react';
import Modal from '@/app/components/Modal';
import { useToast } from '@/app/components/ToastContext';
import { Button, ButtonLink, Empty, Loading, Notice, Tag } from '@/app/components/ui';
import PdfPages from '@/app/student/courses/[code]/read/PdfPages';
import { usePdfPages } from '@/app/student/courses/[code]/read/usePdfPages';
import { roadmapApi } from '@/lib/api/roadmap';
import type { CourseUnits, PageRange, UnitEdit, UnitModule } from '@/lib/api/types';
import { getErrorMessage } from '@/lib/errors';
import { moduleName, testPaperHref } from '@/lib/queries';
import { mergeWithNext, moveTopic, swap } from '@/lib/units';
import UnitContent, { ContentTag } from './UnitContent';
import styles from './RoadmapPanel.module.css';

const bare = (u: UnitEdit): UnitEdit => ({
  id: u.id, title: u.title, topics: u.topics, pages: u.pages.map(({ document, first, last }) => ({ document, first, last })),
});
const students = (n: number) => `${n} ${n === 1 ? 'student' : 'students'}`;

/** The units of one module. Changes are kept here until they are saved, all at once. */
export default function ModuleUnits({ courseCode, module, course, onSaved }: {
  courseCode: string;
  module: UnitModule;
  course: CourseUnits;
  onSaved: (units: CourseUnits) => void;
}) {
  const { showToast } = useToast();
  const [edited, setEdited] = useState<UnitEdit[] | null>(null);
  const [warning, setWarning] = useState(false);
  const [content, setContent] = useState<{ id: string; title: string } | null>(null);
  const [preview, setPreview] = useState<UnitEdit | null>(null);
  const units = edited ?? module.units.map(bare);
  const change = (next: UnitEdit[]) => setEdited(next);
  const patch = (index: number, values: Partial<UnitEdit>) => change(units.map((u, i) => (i === index ? { ...u, ...values } : u)));

  useEffect(() => {
    if (!edited) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [edited]);

  const save = useMutation({
    mutationFn: () => roadmapApi.saveModule(courseCode, module.module_no, units),
    onSuccess: saved => {
      onSaved(saved);
      setEdited(null);
      showToast('Units saved', 'success');
    },
    onError: err => showToast(getErrorMessage(err, 'Couldn’t save the units'), 'error'),
    onSettled: () => setWarning(false),
  });
  const publish = useMutation({
    mutationFn: () => roadmapApi.publish(courseCode, module.module_no),
    onSuccess: saved => {
      onSaved(saved);
      showToast(`${moduleName(module)} is published`, 'success');
    },
    onError: err => showToast(getErrorMessage(err, 'Couldn’t publish the units'), 'error'),
  });
  const busy = save.isPending || publish.isPending;

  const names = new Set(course.documents.map(d => d.name));
  const placed = new Set(units.flatMap(u => u.topics));
  const unplaced = [...module.topics_not_in_a_unit, ...module.topics_without_notes].filter(t => !placed.has(t));
  const problem = units.some(u => !u.title.trim()) ? 'Every unit needs a name.'
    : units.some(u => u.pages.some(p => !(p.first >= 1 && p.last >= p.first))) ? 'Check the page numbers: a range can’t end before it starts.'
    : units.some(u => u.pages.some(p => !names.has(p.document))) ? 'Some pages are from a document that is no longer in the notes. Pick another one or remove them.'
    : '';
  // Units students have begun whose content is about to change.
  const affected = module.units.filter(old => {
    const now = units.find(u => u.id === old.id);
    const { topics, pages } = bare(old);
    return old.started > 0 && (!now || JSON.stringify([now.topics, now.pages]) !== JSON.stringify([topics, pages]));
  });
  const drafts = module.units.filter(u => u.status === 'draft').length;

  return (
    <section className={styles.module} aria-labelledby={`module-${module.module_no}`}>
      <div className={styles.head}>
        <h3 id={`module-${module.module_no}`}>{moduleName(module)}</h3>
        {module.units.length > 0 && (drafts ? <Tag tone="warn">{drafts === module.units.length ? 'Draft' : `${drafts} not published`}</Tag> : <Tag tone="good">Published</Tag>)}
      </div>
      {module.topics_without_notes.length > 0 && (
        <Notice tone="warn">No notes for: {module.topics_without_notes.join(', ')}. Upload notes about {module.topics_without_notes.length === 1 ? 'it' : 'them'} and split again, or put {module.topics_without_notes.length === 1 ? 'it' : 'them'} in a unit yourself.</Notice>
      )}
      {units.length === 0 && <p className={styles.hint}>No units yet.</p>}

      <ol className={styles.units}>
        {units.map((unit, i) => {
          const saved = module.units.find(u => u.id === unit.id);
          const name = unit.title || `Unit ${i + 1}`;
          return (
            <li key={unit.id ?? `new ${unit.topics[0]}`} className={styles.unit}>
              <div className={styles.row}>
                <input className={styles.name} value={unit.title} maxLength={120} aria-label={`Name of unit ${i + 1}`} onChange={e => patch(i, { title: e.target.value })} disabled={busy} />
                <button type="button" className={styles.iconBtn} disabled={busy || i === 0} aria-label={`Move ${name} up`} title="Move up" onClick={() => change(swap(units, i, i - 1))}><ArrowUp size={17} aria-hidden="true" /></button>
                <button type="button" className={styles.iconBtn} disabled={busy || i === units.length - 1} aria-label={`Move ${name} down`} title="Move down" onClick={() => change(swap(units, i, i + 1))}><ArrowDown size={17} aria-hidden="true" /></button>
              </div>
              {!!saved?.started && <p className={styles.hint}>Started by {students(saved.started)}.</p>}

              <ul className={styles.topics} aria-label={`Topics of ${name}`}>
                {unit.topics.map(topic => (
                  <li key={topic}>
                    <span>{topic}</span>
                    {(units.length > 1 || unit.topics.length > 1) && (
                      <TopicTarget label={`Move ${topic}`} placeholder="Move to…" units={units} skip={i} allowNew={unit.topics.length > 1} disabled={busy}
                        onPick={to => change(moveTopic(units, topic, to, course.topic_pages))} />
                    )}
                  </li>
                ))}
              </ul>

              <PageRanges name={name} pages={unit.pages} documents={course.documents.map(d => d.name)} disabled={busy} onChange={pages => patch(i, { pages })} />
              <div className={styles.row}>
                <Button size="sm" disabled={!unit.pages.length} onClick={() => setPreview(unit)}><Eye size={16} aria-hidden="true" />Preview pages</Button>
                {saved?.status === 'published' && <Button size="sm" onClick={() => setContent(saved)}>Cards and quiz</Button>}
                {i < units.length - 1 && <Button size="sm" variant="quiet" disabled={busy} onClick={() => change(mergeWithNext(units, i))}>Merge with the next unit</Button>}
                {saved?.status === 'published' && <ContentTag state={saved.content} />}
              </div>
            </li>
          );
        })}
      </ol>

      {unplaced.length > 0 && (
        <ul className={styles.topics} aria-label="Topics in no unit">
          {unplaced.map(topic => (
            <li key={topic}>
              <span>{topic} <Tag tone="warn">In no unit</Tag></span>
              <TopicTarget label={`Put ${topic} in a unit`} placeholder="Put in…" units={units} allowNew disabled={busy}
                onPick={to => change(moveTopic(units, topic, to, course.topic_pages))} />
            </li>
          ))}
        </ul>
      )}

      {(edited || drafts > 0) && (
        <div className={styles.actions}>
          {edited && <p className={problem ? styles.problem : styles.hint} role="status">{problem || 'Unsaved changes'}</p>}
          {edited && <Button size="sm" variant="quiet" disabled={busy} onClick={() => setEdited(null)}>Discard changes</Button>}
          {edited && <Button size="sm" variant="primary" busy={save.isPending} disabled={busy || !!problem} onClick={() => (affected.length ? setWarning(true) : save.mutate())}>Save units</Button>}
          {!edited && <Button size="sm" variant="primary" busy={publish.isPending} disabled={busy} onClick={() => publish.mutate()}>Publish module</Button>}
        </div>
      )}

      {module.test && module.units.some(u => u.status === 'published') && <TestRow courseCode={courseCode} module={module} />}

      <Modal
        isOpen={warning}
        onClose={() => setWarning(false)}
        title="Change units students have started?"
        busy={save.isPending}
        footer={
          <>
            <Button onClick={() => setWarning(false)} disabled={save.isPending}>Cancel</Button>
            <Button variant="primary" busy={save.isPending} disabled={save.isPending} onClick={() => save.mutate()}>Save units</Button>
          </>
        }
      >
        <ul>{affected.map(u => <li key={u.id}>{u.title}, started by {students(u.started)}</li>)}</ul>
        <p>They keep what they finished: a merged unit counts as done for anyone who finished either part. Steps already done aren’t opened again for topics or pages you add.</p>
      </Modal>
      <Modal isOpen={content !== null} onClose={() => setContent(null)} title={content ? `Cards and quiz: ${content.title}` : ''}>
        {content && <UnitContent courseCode={courseCode} unitId={content.id} />}
      </Modal>
      <Modal isOpen={preview !== null} onClose={() => setPreview(null)} title={preview?.title || 'Pages'}>
        {preview && <PagePreview pages={preview.pages} documents={course.documents} />}
      </Modal>
    </section>
  );
}

/** The test at the end of the module, which has a page of its own. */
function TestRow({ courseCode, module }: { courseCode: string; module: UnitModule }) {
  const { status, published, locked, missing, questions, marks, rechecks } = module.test;
  const state = status === 'making' ? <Tag>Being made…</Tag>
    : status === 'failed' ? <Tag tone="bad">Couldn’t be made</Tag>
    : status === 'none' ? <Tag tone="warn">Not made yet</Tag>
    : missing.length && !locked ? <Tag tone="warn">Doesn’t cover every unit</Tag>
    : published ? <Tag tone="good">Published</Tag> : <Tag tone="warn">Draft</Tag>;
  return (
    <div className={styles.test}>
      <div className={styles.row}>
        <h4>Module test</h4>
        {state}
      </div>
      <p className={styles.hint}>{status === 'ready' ? `${questions} questions, ${marks} marks.` : 'Multiple choice, short and long answers on every unit, the same for everyone.'}</p>
      <ButtonLink size="sm" href={testPaperHref(courseCode, module.module_no)}>{status === 'ready' ? 'Open the test' : 'Go to the test'}</ButtonLink>
      {locked && <ButtonLink size="sm" href={`${testPaperHref(courseCode, module.module_no)}?tab=scripts`}>{rechecks ? `Scripts, ${rechecks} to recheck` : 'Scripts'}</ButtonLink>}
    </div>
  );
}

/** Where a topic goes. A menu that does its thing at once and then shows its label again. */
function TopicTarget({ label, placeholder, units, skip, allowNew, disabled, onPick }: {
  label: string;
  placeholder: string;
  units: UnitEdit[];
  skip?: number;
  allowNew: boolean;
  disabled: boolean;
  onPick: (to: number | 'new') => void;
}) {
  return (
    <select aria-label={label} value="" disabled={disabled} onChange={e => onPick(e.target.value === 'new' ? 'new' : Number(e.target.value))}>
      <option value="" disabled>{placeholder}</option>
      {units.map((u, i) => i !== skip && <option key={i} value={i}>{u.title || `Unit ${i + 1}`}</option>)}
      {allowNew && <option value="new">A new unit</option>}
    </select>
  );
}

function PageRanges({ name, pages, documents, disabled, onChange }: {
  name: string;
  pages: PageRange[];
  documents: string[];
  disabled: boolean;
  onChange: (pages: PageRange[]) => void;
}) {
  const patch = (index: number, values: Partial<PageRange>) => onChange(pages.map((p, i) => (i === index ? { ...p, ...values } : p)));
  // An emptied box is 0 until something is typed, which can't be saved.
  const number = (value: string) => Math.max(0, Math.floor(Number(value)) || 0);
  return (
    <div role="group" aria-label={`Pages of ${name}`} className={styles.pages}>
      {pages.map((p, i) => (
        <div key={i} className={styles.row}>
          <select aria-label="Document" value={p.document} disabled={disabled} onChange={e => patch(i, { document: e.target.value })}>
            {!documents.includes(p.document) && <option value={p.document}>{p.document} (deleted)</option>}
            {documents.map(d => <option key={d} value={d}>{d}</option>)}
          </select>
          <span className={styles.range}>
            pages
            <input type="number" min={1} aria-label="First page" value={p.first || ''} disabled={disabled} onChange={e => patch(i, { first: number(e.target.value) })} />
            to
            <input type="number" min={1} aria-label="Last page" value={p.last || ''} disabled={disabled} onChange={e => patch(i, { last: number(e.target.value) })} />
          </span>
          <button type="button" className={styles.iconBtn} disabled={disabled} aria-label={`Remove pages ${p.first} to ${p.last} of ${p.document}`} onClick={() => onChange(pages.toSpliced(i, 1))}><Trash2 size={17} aria-hidden="true" /></button>
        </div>
      ))}
      {documents.length > 0 && (
        <Button size="sm" variant="quiet" disabled={disabled} onClick={() => onChange([...pages, { document: pages.at(-1)?.document ?? documents[0], first: 1, last: 1 }])}>
          <Plus size={16} aria-hidden="true" />Add pages
        </Button>
      )}
    </div>
  );
}

const ignore = () => {};

function PagePreview({ pages: ranges, documents }: { pages: PageRange[]; documents: CourseUnits['documents'] }) {
  const parts = useMemo(() => ranges.flatMap(p => {
    const doc = documents.find(d => d.name === p.document);
    return doc ? [{ ...p, file_url: doc.file_url }] : [];
  }), [ranges, documents]);
  const { pages, size, error, retry } = usePdfPages(parts);
  if (error) return <Notice onRetry={retry}>{error}</Notice>;
  if (!parts.length || pages?.length === 0) return <Empty>These pages aren’t in the notes.</Empty>;
  if (!pages || !size) return <Loading label="Loading the pages" lines={8} />;
  return (
    <div className={styles.preview}>
      <PdfPages ref={null} pages={pages} firstSize={size} start={0} zoom={1} highlights={[]} onCurrent={ignore} onScan={ignore} />
    </div>
  );
}
