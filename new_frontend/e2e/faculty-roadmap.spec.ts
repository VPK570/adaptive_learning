import { test, expect, type Page } from '@playwright/test';
import { apiPath, loadRun, makePdf } from './support';

const notes = makePdf([1, 2, 3, 4, 5, 6].map(n => [`Notes page ${n}.`]));
type Edit = { id: string | null; title: string; topics: string[]; pages: { document: string; first: number; last: number }[] };

/** One module with two units; saving and publishing answer as the server would. */
async function setUp(page: Page, started = 0) {
  const { code } = loadRun().courses[0];
  const saves: Edit[][] = [];
  const doc = (first: number, last: number) => ({ document: 'Notes.pdf', first, last });
  let status = 'draft';
  let units: Edit[] = [
    { id: 'unit:a', title: 'Junctions and Rectifiers', topics: ['Junctions', 'Rectifiers'], pages: [doc(1, 4)] },
    { id: 'unit:b', title: 'Zener diodes', topics: ['Zener diodes'], pages: [doc(5, 6)] },
  ];
  const all = () => ({
    documents: [{ name: 'Notes.pdf', file_url: `/pdfs/${code}/notes.pdf` }],
    topic_pages: { Junctions: [doc(1, 2)], Rectifiers: [doc(2, 4)], 'Zener diodes': [doc(5, 6)] },
    modules: [{ module_no: 1, title: 'Diodes', topics_not_in_a_unit: [], topics_without_notes: ['Clippers'],
      units: units.map(u => ({ ...u, status, content: { status: status === 'published' ? 'ready' : 'none', error: null, outdated: false }, started: u.id === 'unit:a' ? started : 0, pages: u.pages.map(p => ({ ...p, missing: false })) })) }],
  });
  let exams = ['CAT1', 'CAT2', 'FAT'].map(name => ({ name, modules: [] as number[], confirmed: false }));
  const examData = () => ({ modules: [{ module_no: 1, title: 'Diodes' }, { module_no: 2, title: 'Transistors' }], exams });
  await page.route(apiPath(`/courses/${code}/units`), route => route.fulfill({ json: all() }));
  await page.route(apiPath(`/courses/${code}/modules/1/units`), route => {
    const sent: Edit[] = route.request().postDataJSON().units;
    saves.push(sent);
    units = sent.map((u, i) => ({ ...u, id: u.id ?? `unit:new${i}` }));
    return route.fulfill({ json: all() });
  });
  await page.route(apiPath(`/courses/${code}/modules/1/publish`), route => {
    status = 'published';
    return route.fulfill({ json: all() });
  });
  await page.route(apiPath(`/courses/${code}/exams`), route => route.fulfill({ json: examData() }));
  await page.route(url => url.pathname.startsWith(`/courses/${code}/exams/`), route => {
    const name = route.request().url().split('/').at(-1);
    exams = exams.map(e => (e.name === name ? { ...e, ...route.request().postDataJSON() } : e));
    return route.fulfill({ json: examData() });
  });
  await page.route(apiPath(`/pdfs/${code}/notes.pdf`), route => route.fulfill({ body: notes, contentType: 'application/pdf' }));
  await page.goto(`/faculty/course/${code}?tab=roadmap`);
  await expect(page.getByRole('textbox', { name: 'Name of unit 1' })).toBeVisible({ timeout: 15000 });
  return { saves };
}

test.describe('Faculty roadmap', () => {
  test('split a unit, correct its pages, save and publish', async ({ page }) => {
    const { saves } = await setUp(page);
    await expect(page.getByText('No notes for: Clippers')).toBeVisible();
    await page.getByRole('combobox', { name: 'Move Rectifiers' }).selectOption('new');
    // Page 2 is about both topics, so both units have it.
    await expect(page.getByRole('textbox', { name: 'Name of unit 2' })).toHaveValue('Rectifiers');
    await page.getByRole('textbox', { name: 'Name of unit 1' }).fill('Junctions');
    const pages = page.getByRole('group', { name: 'Pages of Rectifiers' });
    await pages.getByRole('spinbutton', { name: 'Last page' }).fill('1');
    await expect(page.getByRole('button', { name: 'Save units' })).toBeDisabled();
    await pages.getByRole('spinbutton', { name: 'Last page' }).fill('3');
    await page.getByRole('button', { name: 'Move Zener diodes up' }).click();
    await page.getByRole('button', { name: 'Save units' }).click();
    await expect(page.getByText('Units saved')).toBeVisible();
    const doc = (first: number, last: number) => [{ document: 'Notes.pdf', first, last }];
    expect(saves).toEqual([[
      { id: 'unit:a', title: 'Junctions', topics: ['Junctions'], pages: doc(1, 2) },
      { id: 'unit:b', title: 'Zener diodes', topics: ['Zener diodes'], pages: doc(5, 6) },
      { id: null, title: 'Rectifiers', topics: ['Rectifiers'], pages: doc(2, 3) },
    ]]);
    await page.getByRole('button', { name: 'Publish module' }).click();
    await expect(page.getByText('Published', { exact: true })).toBeVisible();
  });

  test('merging a unit students have started asks first', async ({ page }) => {
    const { saves } = await setUp(page, 3);
    await page.getByRole('button', { name: 'Merge with the next unit' }).click();
    await page.getByRole('button', { name: 'Save units' }).click();
    const dialog = page.getByRole('dialog', { name: 'Change units students have started?' });
    await expect(dialog).toContainText('Junctions and Rectifiers, started by 3 students');
    expect(saves).toEqual([]);
    await dialog.getByRole('button', { name: 'Save units' }).click();
    await expect(dialog).toHaveCount(0);
    expect(saves[0]).toEqual([{ id: 'unit:a', title: 'Junctions and Rectifiers', topics: ['Junctions', 'Rectifiers', 'Zener diodes'], pages: [{ document: 'Notes.pdf', first: 1, last: 6 }] }]);
  });

  test('preview shows only the unit’s pages', async ({ page }) => {
    await setUp(page);
    await page.getByRole('button', { name: 'Preview pages' }).nth(1).click();
    const dialog = page.getByRole('dialog', { name: 'Zener diodes' });
    await expect(dialog.getByText('Notes page 5.')).toBeVisible({ timeout: 20000 });
    await expect(dialog.getByRole('region', { name: 'Notes.pdf, page 4' })).toHaveCount(0);
  });

  test('check and change the cards and quiz of a published unit', async ({ page }) => {
    await setUp(page);
    const { code } = loadRun().courses[0];
    const source = { document_id: 'document:n', document: 'Notes.pdf', page: 2, quote: 'one way' };
    let content = {
      status: 'ready', error: null, outdated: false,
      cards: [{ id: 'unit_item:c', topic: 'Junctions', question: 'What does a diode do?', answer: 'Blocks', round: 1, source, edited: false }],
      questions: [{ id: 'unit_item:q', topic: 'Junctions', question: 'Which way?', options: ['One', 'Both'], correct_index: 0, explanation: '', difficulty: 'easy', source, edited: false }],
    };
    const api = `/courses/${code}/units/unit%3Aa`;
    await page.route(apiPath(`${api}/content`), route => {
      if (route.request().method() === 'POST') content = { ...content, status: 'making' };
      return route.fulfill({ json: content });
    });
    await page.route(apiPath(`${api}/items/unit_item%3Ac`), route => {
      content = { ...content, cards: [{ ...content.cards[0], ...route.request().postDataJSON(), edited: true }] };
      return route.fulfill({ json: content });
    });
    await expect(page.getByRole('button', { name: 'Cards and quiz' })).toHaveCount(0);   // still a draft
    await page.getByRole('button', { name: 'Publish module' }).click();
    await page.getByRole('button', { name: 'Cards and quiz' }).first().click();
    const dialog = page.getByRole('dialog', { name: /^Cards and quiz: Junctions/ });
    await expect(dialog.getByText('Easy. Notes.pdf, page 2: “one way”')).toBeVisible();
    await dialog.getByRole('button', { name: 'Edit Round 1: What does a diode do?' }).click();
    await dialog.getByRole('textbox', { name: 'Answer' }).fill('');
    await expect(dialog.getByRole('button', { name: 'Save' })).toBeDisabled();
    await dialog.getByRole('textbox', { name: 'Answer' }).fill('Conducts one way');
    await dialog.getByRole('button', { name: 'Save' }).click();
    await expect(dialog.getByText('Conducts one way')).toBeVisible();
    await dialog.getByRole('button', { name: 'Make all again' }).click();
    await expect(dialog.getByText('your edits too')).toBeVisible();
    await dialog.getByRole('button', { name: 'Make all again' }).click();
    await expect(dialog.getByText('The cards and quiz are being made.')).toBeVisible();
  });

  test('confirm the portions of an exam and take that back', async ({ page }) => {
    await setUp(page);
    const cat1 = page.getByRole('group', { name: 'CAT1' });
    await expect(cat1.getByRole('button', { name: 'Confirm portions' })).toBeDisabled();
    await cat1.getByRole('checkbox', { name: 'Module 1: Diodes' }).check();
    await cat1.getByRole('button', { name: 'Confirm portions' }).click();
    await expect(cat1.getByText('Confirmed', { exact: true })).toBeVisible();
    await cat1.getByRole('button', { name: 'Mark as not confirmed' }).click();
    await expect(cat1.getByText('Not confirmed')).toBeVisible();
    await expect(cat1.getByRole('checkbox', { name: 'Module 1: Diodes' })).toBeChecked();
  });
});
