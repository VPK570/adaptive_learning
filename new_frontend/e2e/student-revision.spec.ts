import { test, expect, type Page } from '@playwright/test';
import type { ModuleRevision, PracticeRound, RevisionItem, RevisionNotes } from '../src/lib/api/types';
import { apiPath, loadRun, shots } from './support';

const { courses: [course, second] } = loadRun();
const HREF = `/student/revision/${course.code}/1`;
const API = `/courses/${course.code}/modules/1/revision`;
const source = { document_id: 'document:n', document: 'Notes.pdf', page: 4, quote: 'conducts in one direction only' };

const item = (over: Partial<RevisionItem>): RevisionItem => ({
  key: 'k1', kind: 'mcq', question: 'Which way does a diode conduct?', topic: 'Diodes', source, why: 'wrong', corrected: false,
  missed: [{ where: 'quiz', times: 2 }, { where: 'test', times: 1 }], said: 'Both ways', marks: null, slow_ms: null, answer: null, ...over,
});
const ITEMS = [
  item({}),
  item({ key: 'k2', kind: 'written', question: 'Explain why the depletion layer widens under reverse bias.', why: 'partly', said: 'It gets bigger because of the voltage.',
    missed: [{ where: 'test', times: 1 }], marks: { got: 3, of: 8 }, source: { ...source, page: 7 } }),
  item({ key: 'k3', kind: 'card', question: 'What is the knee voltage of silicon?', why: 'slow', missed: [], said: null, slow_ms: 64_000, source: null }),
  item({ key: 'k4', question: 'What does a rectifier do?', corrected: true, answer: 'It turns AC into DC.', missed: [{ where: 'flashcards', times: 1 }], said: null }),
];
const MODULE: ModuleRevision = { module_no: 1, title: 'Semiconductor diodes', unmarked: 0, items: ITEMS, round: null };

const locked = 'Finish “Transistors” and “Amplifiers”, then take the module test.';
const OVERVIEW = { subjects: [
  { course_code: course.code, course_name: course.name, icon: 'circuit', modules: [
    { module_no: 1, title: 'Semiconductor diodes', locked: null, unit_left: null, test: 'ready', to_correct: 3, corrected: 1 },
    { module_no: 2, title: 'Rectifiers', locked: null, unit_left: null, test: 'ready', to_correct: 0, corrected: 5 },
    { module_no: 3, title: 'Transistors', locked, unit_left: 'unit:t', test: 'locked', to_correct: 0, corrected: 0 },
    { module_no: 4, title: 'Oscillators', locked: 'You’ve finished the units. Revision opens after the module test, which your faculty hasn’t published yet.', unit_left: null, test: 'making', to_correct: 0, corrected: 0 },
  ] },
  { course_code: second.code, course_name: second.name, icon: null, modules: [
    { module_no: 1, title: 'Sets', locked: 'Take the module test to open this.', unit_left: null, test: 'open', to_correct: 0, corrected: 0 },
  ] },
] };

const mock = (page: Page, path: string, json: unknown) => page.route(apiPath(path), route => route.fulfill({ json }));
const noOverflow = async (page: Page) =>
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);

test.describe('Revision', () => {
  test('the contents page has open modules with what is left to correct, and says why others are locked', async ({ page }) => {
    await mock(page, '/students/me/revision', OVERVIEW);
    await mock(page, API, MODULE);
    await page.goto('/student/dashboard');
    await page.getByRole('navigation', { name: 'Primary' }).getByRole('link', { name: 'Revision' }).click();
    await expect(page).toHaveURL('/student/revision');
    const first = page.getByRole('region', { name: course.name });
    await expect(first.getByRole('listitem')).toHaveCount(4);
    await expect(first.getByRole('link', { name: /Module 1.*Semiconductor diodes.*3 to correct, 1 corrected/ })).toBeVisible();
    await expect(first.getByText('All 5 corrected')).toBeVisible();
    await expect(first.getByText(locked)).toBeVisible();
    await expect(first.getByRole('link', { name: 'Go to the unit for Transistors' })).toHaveAttribute('href', `/student/courses/${course.code}/roadmap?unit=unit%3At`);
    await expect(first.getByText(/hasn’t published yet/)).toBeVisible();
    await expect(first.getByRole('link', { name: /Oscillators/ })).toHaveCount(0);
    await expect(page.getByRole('link', { name: 'Go to the test for Sets' })).toHaveAttribute('href', `/student/courses/${second.code}/module-test/1`);
    await shots(page, 'revision-contents');
    await page.setViewportSize({ width: 360, height: 780 });
    await noOverflow(page);
    await first.getByRole('link', { name: /Semiconductor diodes/ }).click();
    await expect(page).toHaveURL(HREF);
  });

  test('without a roadmap the page says how a module opens', async ({ page }) => {
    await page.goto('/student/revision'); // the real backend: neither course has units
    await expect(page.getByText('Nothing to revise yet')).toBeVisible({ timeout: 10000 });
    await expect(page.getByText(/finished its units on the roadmap and handed in its test/)).toBeVisible();
    await shots(page, 'revision-empty');
  });

  test('a locked module opened by its address says what is left', async ({ page }) => {
    await page.route(apiPath(API), route => route.fulfill({ status: 403, json: { detail: locked } }));
    await page.goto(HREF);
    await expect(page.getByRole('main').getByRole('alert')).toContainText(locked, { timeout: 20000 });
  });

  test('each mistake says what happened, and corrected ones stay with their correction', async ({ page }) => {
    await mock(page, API, { ...MODULE, unmarked: 1 });
    await page.goto(HREF);
    await expect(page.getByText('1 answer in your module test isn’t marked yet.')).toBeVisible({ timeout: 10000 });
    const open = page.getByRole('region', { name: 'To correct (3)' }).getByRole('listitem');
    await expect(open.nth(0)).toContainText('Wrong in the quiz twice, in the module test.');
    await expect(open.nth(0)).toContainText('You answered: Both ways');
    await expect(open.nth(1)).toContainText('Partly right in the module test, 3 of 8 marks.');
    await expect(open.nth(2)).toContainText('Slow. It took you 1 min 04 s, longer than usual for you.');
    await expect(open.nth(0)).toContainText('still empty');
    await expect(open.nth(0).getByRole('link', { name: /Go to PDF, page 4/ })).toHaveAttribute('href', /read\?doc=Notes\.pdf&page=4&mark=4&quote=/);
    await expect(open.nth(2).getByRole('link')).toHaveCount(0);
    const done = page.getByRole('region', { name: 'Corrected (1)' }).getByRole('listitem');
    await expect(done).toContainText('Corrected:It turns AC into DC.');
    await expect(done.getByRole('button', { name: /Practise again/ })).toBeVisible();
    await shots(page, 'revision-module');
    await page.setViewportSize({ width: 360, height: 780 });
    await noOverflow(page);
  });

  test('a module without mistakes has a short summary', async ({ page }) => {
    await mock(page, API, { ...MODULE, items: [] });
    await mock(page, `${API}/notes`, { status: 'none', error: null, notes: null, made_at: null, new_mistakes: 0 });
    await page.goto(HREF);
    await expect(page.getByText('Not a single correction')).toBeVisible({ timeout: 10000 });
    await page.getByRole('link', { name: 'Short summary' }).click();
    await expect(page.getByText('A short summary of this module')).toBeVisible();
  });
});

/** A round on a small stand-in for the server, which gives answers away only when it gets one. */
async function practise(page: Page) {
  const open = [
    { position: 0, key: 'k1', kind: 'mcq', question: ITEMS[0].question, version: 'v1', why: 'wrong', options: ['Both ways', 'One way', 'Not at all'], marks: null, state: 'open' },
    { position: 1, key: 'k3', kind: 'card', question: ITEMS[2].question, version: 'v1', why: 'slow', options: null, marks: null, state: 'open' },
    { position: 2, key: 'k2', kind: 'written', question: ITEMS[1].question, version: 'v1', why: 'partly', options: null, marks: 8, state: 'open' },
  ];
  const solutions = [
    { correct_index: 1, answer: 'The junction blocks current the other way.', points: null, topic: 'Diodes', source },
    { correct_index: null, answer: 'About 0.7 V', points: null, topic: 'Diodes', source: null },
    { correct_index: null, answer: 'Carriers are pulled away from the junction.', points: [{ text: 'Carriers move away', marks: 4, made: null }, { text: 'Ions stay behind', marks: 4, made: null }], topic: 'Diodes', source },
  ];
  let round = { round: 1, left: 3, items: open } as unknown as PracticeRound;
  const sent: Record<string, unknown>[] = [];
  const reply = (position: number, change: object) => {
    const items = round.items.map((i, n) => (n === position ? { ...i, ...change } : i)) as PracticeRound['items'];
    round = { ...round, items, left: items.filter(i => i.state === 'open' || i.state === 'answered').length };
    return { json: { round, rewards: null } };
  };
  await mock(page, API, MODULE);
  await page.route(apiPath(`${API}/practice`), route => route.fulfill({ json: { round } }));
  await page.route(apiPath(`${API}/practice/answer`), route => {
    const body = route.request().postDataJSON();
    sent.push(body);
    const { position, choice = null, text = '' } = body;
    const mcq = round.items[position].state !== 'gone' && choice !== null;
    return route.fulfill(reply(position, {
      ...solutions[position], choice, text, state: mcq ? 'done' : 'answered', corrected: mcq && choice === solutions[position].correct_index, result: mcq ? (choice === solutions[position].correct_index ? 'right' : 'wrong') : null,
    }));
  });
  await page.route(apiPath(`${API}/practice/rate`), route => {
    const body = route.request().postDataJSON();
    sent.push(body);
    const { position, known, points } = body;
    return route.fulfill(reply(position, {
      state: 'done', corrected: !!known, result: known || points?.every(Boolean) ? 'right' : points?.some(Boolean) ? 'partly' : 'wrong',
      points: points ? solutions[position].points!.map((p, i) => ({ ...p, made: points[i] })) : null,
    }));
  });
  return sent;
}

test.describe('Practising again', () => {
  test('a round goes from question to question with the keyboard, and shows an answer only after the student’s own', async ({ page }) => {
    const sent = await practise(page);
    await page.goto(HREF);
    await page.getByRole('button', { name: 'Practise 3 questions' }).click();
    await expect(page).toHaveURL(`${HREF}/practise`);
    const heading = page.getByRole('heading', { level: 1 });
    await expect(heading).toHaveText(ITEMS[0].question, { timeout: 10000 });
    await expect(heading).toBeFocused();
    await expect(page.getByText('Question 1 of 3')).toBeVisible();
    await expect(page.getByText('Correct answer')).toHaveCount(0);
    await expect(page.getByRole('link', { name: /Go to PDF/ })).toHaveCount(0);
    await shots(page, 'practise-question');
    await page.keyboard.press('Tab');
    await page.keyboard.press('Tab');
    await page.keyboard.press('Enter');
    await expect(page.getByText('Right. Corrected!')).toBeVisible();
    await expect(page.getByRole('button', { name: /One way.*Your answer, correct/ })).toBeVisible();
    await expect(page.getByRole('link', { name: /Go to PDF, page 4/ })).toBeVisible();
    await shots(page, 'practise-answered');
    await page.getByRole('button', { name: 'Next question' }).click();

    await expect(heading).toHaveText(ITEMS[2].question);
    await expect(page.getByText('About 0.7 V')).toHaveCount(0);
    await page.getByRole('button', { name: 'Compare with the answer' }).click();
    await expect(page.getByText('About 0.7 V')).toBeVisible();
    await page.getByRole('button', { name: 'Got it' }).click();
    await page.getByRole('button', { name: 'Next question' }).click();

    await page.getByLabel(/Your answer/).fill('The carriers leave.');
    await page.getByRole('button', { name: 'Compare with the answer' }).click();
    await page.getByLabel('Carriers move away').check();
    await shots(page, 'practise-written');
    await page.getByRole('button', { name: 'I had 1 of 2' }).click();
    await expect(page.getByText('Partly right. It stays on your list.')).toBeVisible();
    await expect(page.getByText('Missing: Ions stay behind')).toBeVisible();
    await page.getByRole('button', { name: 'Finish' }).click();
    await expect(heading).toHaveText('2 of 3 corrected');
    await shots(page, 'practise-finished');
    expect(sent.map(({ latency_ms: _ms, ...body }) => body)).toEqual([
      { round: 1, position: 0, version: 'v1', choice: 1 }, { round: 1, position: 1, version: 'v1', text: '' }, { round: 1, position: 1, known: true },
      { round: 1, position: 2, version: 'v1', text: 'The carriers leave.' }, { round: 1, position: 2, points: [true, false] },
    ]);
    await page.getByRole('link', { name: 'Back to the list' }).last().click();
    await expect(page).toHaveURL(HREF);
  });

  test('a reload goes on in the same place, and a double click answers once', async ({ page }) => {
    const sent = await practise(page);
    await page.goto(`${HREF}/practise`);
    await page.getByRole('button', { name: /Both ways/ }).dblclick({ timeout: 10000 });
    await expect(page.getByText('Not this time.')).toBeVisible();
    expect(sent).toHaveLength(1);
    await page.reload();
    await expect(page.getByText('Question 2 of 3')).toBeVisible({ timeout: 10000 });
    await page.setViewportSize({ width: 360, height: 780 });
    await noOverflow(page);
  });

  test('a question that was just corrected by faculty is shown anew', async ({ page }) => {
    await practise(page);
    await page.route(apiPath(`${API}/practice/answer`), route => route.fulfill({ status: 409, json: { detail: 'Your faculty has just corrected this question. Here is the new version.' } }));
    await page.goto(`${HREF}/practise`);
    await page.getByRole('button', { name: /One way/ }).click({ timeout: 10000 });
    await expect(page.getByText(/just corrected this question/)).toBeVisible();
    await expect(page.getByText('Question 1 of 3')).toBeVisible();
  });
});

test.describe('Revision notes', () => {
  const NOTES: RevisionNotes = {
    status: 'ready', error: null, made_at: '2026-12-20T10:00:00Z', new_mistakes: 0, notes: { summary: false, sections: [
      { title: 'Diodes', pages: [], paragraphs: [
        { text: 'A diode lets current through in one direction only. Connected the other way round it blocks, and only a tiny leakage current is left.', source },
        { text: 'Under reverse bias the carriers are pulled away from the junction, so the depletion layer gets wider.', source: { ...source, page: 7 } }] },
      { title: 'Knee voltage', paragraphs: [], pages: [{ ...source, page: 9 }] },
    ] },
  };

  test('notes are written once, on request, and link to their pages', async ({ page }) => {
    await mock(page, API, MODULE);
    let state: RevisionNotes = { status: 'none', error: null, made_at: null, new_mistakes: 0, notes: null };
    let asked = 0;
    await page.route(apiPath(`${API}/notes`), route => {
      if (route.request().method() === 'POST') { asked += 1; state = { ...state, status: 'making' }; }
      return route.fulfill({ json: state });
    });
    await page.goto(`${HREF}/notes`);
    const write = page.getByRole('button', { name: 'Write my notes' });
    await expect(write).toBeVisible({ timeout: 10000 });
    expect(asked).toBe(0); // opening the page asks for nothing
    await write.click();
    await expect(page.getByText('Your notes are being written.')).toBeVisible();
    await shots(page, 'notes-making');
    state = NOTES;
    const notes = page.getByRole('article', { name: 'Your notes' });
    await expect(notes.getByRole('heading', { name: 'Diodes' })).toBeVisible({ timeout: 10000 });
    await expect(notes.getByRole('link', { name: /Go to PDF, page 4/ })).toHaveAttribute('href', /mark=4&quote=conducts/);
    await expect(notes.getByRole('link', { name: /Go to PDF, page 9/ })).toBeVisible();
    await expect(page.getByRole('button', { name: /Update|Write/ })).toHaveCount(0);
    expect(asked).toBe(1);
    await shots(page, 'notes');
    await page.setViewportSize({ width: 360, height: 780 });
    await noOverflow(page);
  });

  test('an update is offered for new mistakes, and a failure keeps the old notes', async ({ page }) => {
    await mock(page, API, MODULE);
    let state: RevisionNotes = { ...NOTES, new_mistakes: 2 };
    await page.route(apiPath(`${API}/notes`), route => {
      if (route.request().method() === 'POST') state = { ...state, status: 'failed', error: 'The AI service didn’t answer. Try again in a few minutes.' };
      return route.fulfill({ json: state });
    });
    await page.goto(`${HREF}/notes`);
    await expect(page.getByText('2 new mistakes since these notes were written.')).toBeVisible({ timeout: 10000 });
    await shots(page, 'notes-update');
    await page.getByRole('button', { name: 'Update my notes' }).click();
    await expect(page.getByRole('main').getByRole('alert')).toContainText('The AI service didn’t answer. Try again in a few minutes. The ones you had are still here.');
    await expect(page.getByRole('article', { name: 'Your notes' })).toContainText('A diode lets current through');
    await expect(page.getByRole('button', { name: 'Try again' })).toBeVisible();
  });
});

test.describe('Navigation', () => {
  for (const [name, projects] of [['six', false], ['seven', true]] as const) {
    test(`the phone tab bar has room for ${name} readable tabs`, async ({ page }) => {
      if (projects) {
        await page.route(apiPath('/collab/status'), route => route.fulfill({ json: { enabled: true } }));
        await page.route(/\/collab\//, route => route.fulfill({ json: { enabled: true } }));
      }
      await page.setViewportSize({ width: 360, height: 780 });
      await page.goto('/student/revision');
      const tabs = page.getByRole('navigation', { name: 'Primary' }).getByRole('link');
      await expect(tabs).toHaveCount(projects ? 7 : 6, { timeout: 10000 });
      for (const tab of await tabs.all()) {
        const box = (await tab.boundingBox())!;
        expect(box.height).toBeGreaterThanOrEqual(44);
        // The label that is shown is not cut off.
        const cut = await tab.evaluate(el => [...el.querySelectorAll('span')].filter(s => s.clientWidth > 1).some(s => s.scrollWidth > s.clientWidth));
        expect(cut, await tab.innerText()).toBe(false);
      }
      await noOverflow(page);
      await shots(page, `tabs-${name}`);
    });
  }

  test('Go to finds the revision page, and shows every page', async ({ page }) => {
    await page.goto('/student/dashboard');
    await page.getByRole('button', { name: /Go to/ }).click();
    const dialog = page.getByRole('dialog', { name: 'Go to' });
    for (const name of ['Home', 'Quiz', 'Flashcards', 'Revision', 'Progress', 'Rewards', 'Profile']) {
      await expect(dialog.getByRole('option', { name, exact: true })).toBeVisible();
    }
    await dialog.getByRole('combobox').fill('revi');
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL('/student/revision');
  });

  test('the skip link is out of sight until the keyboard gets to it', async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 780 });
    await mock(page, API, MODULE);
    await page.goto(HREF);
    await expect(page.getByRole('heading', { name: 'Corrections' })).toBeVisible({ timeout: 10000 });
    const link = page.getByRole('link', { name: 'Skip to main content' });
    await page.mouse.wheel(0, 900);
    await page.mouse.click(6, 300);
    await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(300);
    await expect(link).not.toBeInViewport();
    // It is the first stop of the Tab key on a fresh page.
    await page.reload();
    await expect(page.getByRole('heading', { name: 'Corrections' })).toBeVisible({ timeout: 10000 });
    await page.keyboard.press('Tab');
    await expect(link).toBeFocused();
    await expect(link).toBeInViewport();
    await page.keyboard.press('Enter');
    await expect(link).not.toBeInViewport();
    await expect(page.locator('#main-content')).toBeFocused();
  });
});
