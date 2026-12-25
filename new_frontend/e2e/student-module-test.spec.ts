import { test, expect, type Page, type BrowserContext } from '@playwright/test';
import { apiPath, loadRun, shots } from './support';

const items = [
  { id: 'q1', type: 'mcq', marks: 1, question: 'Which way does a diode conduct?', options: ['Both ways', 'From anode to cathode', 'From cathode to anode', 'Neither way'] },
  { id: 'q2', type: 'mcq', marks: 1, question: 'What does a Zener diode do in breakdown?', options: ['It burns out', 'It holds its voltage', 'It stops conducting', 'It stores charge'] },
  { id: 'q3', type: 'short_answer', marks: 3, question: 'Explain why a diode blocks current under reverse bias.', options: null },
  { id: 'q4', type: 'long_answer', marks: 8, question: 'Compare a half-wave and a bridge rectifier. Say what each needs, what comes out, and when you would pick it.', options: null },
];
const source = { document_id: 'document:d1', document: 'Diodes.pdf', page: 4, quote: 'A diode conducts in one direction' };
const base = { topic: 'Junctions', difficulty: 'easy', source, blank: false, text: '', choice: null, options: null, correct_index: null, points: null, pace: null, recheck: null, can_recheck: false, changes: [] };
/** What came back: one right, one wrong, one partly right, and one that couldn't be marked yet. */
const reportItems = [
  { ...base, ...items[0], number: 1, result: 'right', marks: 1, of: 1, choice: 1, correct_index: 1, answer: 'Forward bias narrows the depletion layer.', ms: 21_000, pace: 'quick' },
  { ...base, ...items[1], number: 2, topic: 'Zener diodes', result: 'wrong', marks: 0, of: 1, choice: 2, correct_index: 1, answer: 'In breakdown the voltage hardly changes with the current.', ms: 64_000 },
  { ...base, ...items[2], number: 3, result: 'partly', marks: 2, of: 3, can_recheck: true, ms: 258_000, pace: 'slow',
    text: 'The outside voltage pulls the carriers away from the junction.\nThe depletion   layer grows, so almost nothing flows.', answer: 'Reverse bias pulls the carriers away, the depletion layer widens, and only a tiny leakage current is left.',
    points: [{ text: 'Carriers are pulled away from the junction', marks: 1, given: 1, evidence: 'pulls the carriers away from the junction' }, { text: 'The depletion layer gets wider', marks: 1, given: 1, evidence: 'The depletion layer grows' }, { text: 'A small leakage current stays', marks: 1, given: 0, evidence: null }] },
  { ...base, ...items[3], number: 4, topic: 'Rectifiers', result: 'unmarked', marks: null, of: 8, ms: 600_000, text: 'A bridge uses four diodes and passes both halves.', answer: 'A half-wave rectifier uses one diode, a bridge uses four.',
    points: [{ text: 'Number of diodes in each', marks: 4, given: null, evidence: null }, { text: 'Which halves of the cycle pass', marks: 4, given: null, evidence: null }] },
];
const card = { state: 'ready', script_id: 'test_script:s1', submitted_at: new Date().toISOString(), marks: 3, total: 13, unmarked: 1, unmarked_marks: 8, counts: { right: 1, partly: 1, wrong: 1 },
  topics: [{ topic: 'Junctions', marks: 3, of: 4, level: 'strong' }, { topic: 'Zener diodes', marks: 0, of: 1, level: 'weak' }], items: reportItems };
type Edit = { question_id: string; text: string; choice: number | null; flagged: boolean; base_rev: number; writer: string; seq: number; ms: number };

/** A server with the rules of app/script.py, for as long as the context lives. */
class Server {
  state = 'open';
  answers: Record<string, any> = {};
  down = false;
  submits = 0;
  report: Record<string, unknown> = { state: 'marking', marked: 1, written: 2 };
  constructor(readonly code: string) {}

  test() {
    const taking = this.state === 'in_progress';
    return { state: this.state, units_left: this.state === 'locked' ? [{ id: 'unit:u2', title: 'Rectifiers' }] : [], questions: 4, marks: 13, submitted_at: null, module_no: 1, title: 'Diodes',
      kinds: { mcq: 2, short_answer: 1, long_answer: 1 },
      ...(taking && { script_id: `test_script:${this.code}`, items, answers: Object.fromEntries(Object.entries(this.answers).map(([id, { text, choice, flagged, rev }]) => [id, { text, choice, flagged, rev }])) }) };
  }

  save(edits: Edit[]) {
    const saved: Record<string, any> = {};
    for (const e of edits) {
      const was = this.answers[e.question_id] ?? { text: '', choice: null, flagged: false, rev: 0, writer: '', seq: 0 };
      const same = was.text === e.text && was.choice === e.choice && was.flagged === e.flagged;
      const mine = was.writer === e.writer;
      if (!same && (mine ? e.seq > was.seq : e.base_rev === was.rev)) this.answers[e.question_id] = { ...e, rev: was.rev + 1 };
      const now = this.answers[e.question_id] ?? was;
      saved[e.question_id] = { rev: now.rev, ...(!same && !mine && e.base_rev !== was.rev && { newer: { text: now.text, choice: now.choice, flagged: now.flagged, rev: now.rev } }) };
    }
    return saved;
  }

  async listen(context: BrowserContext) {
    const base = `/courses/${this.code}/modules/1/test`;
    await context.route(apiPath(base), route => (this.down ? route.abort() : route.fulfill({ json: this.test() })));
    await context.route(apiPath(`${base}/start`), route => { this.state = 'in_progress'; return route.fulfill({ json: this.test() }); });
    await context.route(apiPath(`${base}/answers`), route => (this.down ? route.abort() : route.fulfill({ json: { saved: this.save(route.request().postDataJSON().answers) } })));
    await context.route(apiPath(`${base}/report`), route => route.fulfill({ json: { module_no: 1, title: 'Diodes', ...this.report } }));
    await context.route(apiPath(`${base}/submit`), route => {
      if (this.down) return route.abort();
      this.submits += 1;
      const saved = this.save(route.request().postDataJSON().answers);
      const submitted = !Object.values(saved).some(s => s.newer);
      if (submitted) this.state = 'marking';
      return route.fulfill({ json: { submitted, saved, step_reward: submitted ? { step: 'module_test', xp_awarded: 20, xp_total: 155, level: 2, streak_days: 5, new_badges: [], duplicate: false, capped: false } : null } });
    });
  }
}

async function open(page: Page, state = 'in_progress') {
  const { code } = loadRun().courses[0];
  const server = new Server(code);
  server.state = state;
  await server.listen(page.context());
  const url = `/student/courses/${code}/module-test/1`;
  await page.goto(url);
  return { server, url };
}
const answer = (page: Page) => page.getByRole('textbox', { name: 'Your answer' });
const bubble = (page: Page, n: number) => page.getByRole('navigation', { name: 'Questions' }).getByRole('button', { name: new RegExp(`^Question ${n},`) });
const handIn = async (page: Page) => {
  await page.getByRole('button', { name: 'Review and hand in' }).click();
  await page.getByRole('button', { name: 'Hand in', exact: true }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Hand in' }).click();
};

test.describe('Module test', () => {
  test('take the test and hand it in', async ({ page }) => {
    const { server } = await open(page, 'open');
    await expect(page.getByText('13 marks', { exact: false })).toBeVisible({ timeout: 15000 });
    await shots(page, 'test-cover');
    await page.getByRole('button', { name: 'Open the booklet' }).click();
    await expect(page.getByRole('heading', { name: 'Which way does a diode conduct?' })).toBeVisible();
    // Nothing to be distracted by.
    await expect(page.getByRole('link', { name: 'Home' })).toHaveCount(0);
    await page.getByRole('radio', { name: 'From anode to cathode' }).check();
    await expect(bubble(page, 1)).toHaveAccessibleName('Question 1, answered');
    await shots(page, 'test-choice');
    await page.getByRole('button', { name: 'Next' }).click();
    await expect(page.getByRole('heading', { name: 'What does a Zener diode do in breakdown?' })).toBeFocused();
    await page.getByRole('button', { name: 'Flag to come back to' }).click();
    await bubble(page, 3).click();
    await answer(page).fill('The outside voltage pulls the carriers away from the junction.\nThe depletion layer grows, so almost nothing flows.');
    await shots(page, 'test-written');
    await expect(page.getByText('Saved', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Next' }).click();
    await page.getByRole('button', { name: 'Review answers' }).click();
    await expect(page.getByText('Questions 2 and 4 are still blank.', { exact: false })).toBeVisible();
    await shots(page, 'test-review');
    // Straight from typing to handing in: the last words go along.
    await bubble(page, 4).click();
    await answer(page).fill('A bridge uses four diodes and passes both halves.');
    await handIn(page);
    await expect(page.getByRole('heading', { name: 'Handed in' })).toBeVisible();
    await expect(page.getByText('1 of 2 written answers marked.')).toBeVisible();
    await shots(page, 'report-waiting');
    await expect(page.getByText('20 XP for finishing the module test')).toBeVisible();
    expect(server.answers).toMatchObject({ q1: { choice: 1 }, q2: { flagged: true, choice: null }, q4: { text: 'A bridge uses four diodes and passes both halves.' } });
    expect(server.submits).toBe(1);
    expect(await page.evaluate(() => Object.keys(localStorage).filter(k => k.startsWith('test-answers')))).toEqual([]);
  });

  test('a lost connection and a reload lose nothing', async ({ page }) => {
    const { server } = await open(page);
    await bubble(page, 3).click();
    await answer(page).fill('Saved words');
    await expect(page.getByText('Saved', { exact: true })).toBeVisible();
    await expect.poll(() => server.answers.q3?.text).toBe('Saved words');
    server.down = true;
    await answer(page).fill('Saved words and more');
    await expect(page.getByText('your answers are kept in this browser', { exact: false })).toBeVisible();
    // Handing in doesn't work either, and says so.
    await handIn(page);
    await expect(page.getByText('Your answers are still here. Try again.', { exact: false })).toBeVisible();
    expect(server.answers.q3.text).toBe('Saved words');
    server.down = false;
    await page.reload();
    await bubble(page, 3).click();
    await expect(answer(page)).toHaveValue('Saved words and more');
    await expect.poll(() => server.answers.q3.text).toBe('Saved words and more');
    await expect(page.getByText('Saved', { exact: true })).toBeVisible();
  });

  test('two tabs: the older text never replaces the newer one unasked', async ({ page }) => {
    const { server, url } = await open(page);
    await bubble(page, 3).click();
    const other = await page.context().newPage();
    await other.goto(url);
    await bubble(other, 3).click();
    await answer(other).fill('Written in the second tab');
    await expect.poll(() => server.answers.q3?.text).toBe('Written in the second tab');
    await answer(page).fill('Written in the first tab');
    await expect(page.getByText('This answer was also changed in another tab', { exact: false })).toBeVisible();
    expect(server.answers.q3.text).toBe('Written in the second tab');
    await page.getByRole('button', { name: 'Review and hand in' }).click();
    await expect(page.getByRole('button', { name: 'Hand in', exact: true })).toBeDisabled();
    await bubble(page, 3).click();
    await page.getByRole('button', { name: 'Keep the one here' }).click();
    await expect.poll(() => server.answers.q3.text).toBe('Written in the first tab');
    await handIn(page);
    await expect(page.getByRole('heading', { name: 'Handed in' })).toBeVisible();
  });

  test('the report card, and back from the PDF', async ({ page }) => {
    const { server, url } = await open(page, 'marking');
    await expect(page.getByText('1 of 2 written answers marked.')).toBeVisible({ timeout: 15000 });
    // It turns into the report card by itself.
    server.report = card;
    await expect(page.getByRole('heading', { name: 'Report card' })).toBeVisible({ timeout: 15000 });
    await expect(page.getByText('out of 13').first()).toBeVisible();
    await expect(page.getByText('One answer, worth 8 marks, couldn’t be marked yet.', { exact: false })).toBeVisible();
    const marks = await page.getByRole('region', { name: 'Marks', exact: true }).getByRole('listitem').locator('strong').allTextContents();
    expect(marks).toEqual(['1', '0', '2', '?', '3']);                         // the total is their sum
    await expect(page.getByText('You took your time on question 3: 4 min 18 s.')).toBeVisible();
    const third = page.getByRole('article', { name: 'Question 3, partly right' });
    await expect(third).toContainText('1 of 1');
    await expect(third.getByText('layer grows', { exact: false }).first()).toBeVisible();
    await expect(third).toContainText('slower than usual for you');
    await expect(page.getByRole('article', { name: 'Question 4, not marked yet' })).toContainText('it isn’t a zero');
    await page.waitForTimeout(2200);
    await shots(page, 'report-card');
    await third.getByRole('link', { name: /Go to PDF, page 4/ }).click();
    await expect(page).toHaveURL(/\/read\?/);
    await page.goBack();
    await expect(page.getByRole('article', { name: 'Question 3, partly right' }).getByRole('link', { name: /Go to PDF/ })).toBeFocused();
    await page.setViewportSize({ width: 360, height: 740 });
    await page.goto(url);
    await expect(page.getByRole('heading', { name: 'Report card' })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  });

  test('ask for a recheck and see what became of it', async ({ page }) => {
    const { server, url } = await open(page, 'ready');
    server.report = card;
    let reason = '';
    await page.route(u => u.pathname.endsWith('/report/questions/q3/recheck'), route => {
      reason = route.request().postDataJSON().reason;
      server.report = { ...card, items: reportItems.map(i => (i.id === 'q3' ? { ...i, can_recheck: false, recheck: { status: 'open', reason } } : i)) };
      return route.fulfill({ json: { module_no: 1, title: 'Diodes', ...server.report } });
    });
    await page.goto(url);
    // Not offered on multiple choice, nor on an answer without marks.
    await expect(page.getByRole('button', { name: /^Ask for a recheck/ })).toHaveCount(1);
    await page.getByRole('button', { name: 'Ask for a recheck of question 3' }).click();
    await page.getByRole('textbox', { name: /What should your faculty look at/ }).fill('I wrote “almost nothing flows”.');
    await page.getByRole('button', { name: 'Send request' }).click();
    const third = page.getByRole('article', { name: /^Question 3/ });
    await expect(third).toContainText('Recheck requested');
    await expect(third).toContainText('You wrote: “I wrote “almost nothing flows”.”');
    await expect(page.getByRole('button', { name: /^Ask for a recheck/ })).toHaveCount(0);
    await shots(page, 'report-recheck-open');
    server.report = { ...card, marks: 4, counts: { right: 2, partly: 0, wrong: 1 }, items: reportItems.map(i => (i.id === 'q3' ? { ...i, result: 'right', marks: 3, can_recheck: false,
      points: i.points.map(p => ({ ...p, given: 1 })), recheck: { status: 'answered', reason }, changes: [{ before: 2, after: 3, note: 'You’re right, that is the leakage current.', at: new Date().toISOString() }] } : i)) };
    await page.reload();
    await expect(third).toContainText('Recheck answered');
    await expect(third).toContainText('Changed from 2 to 3 by your faculty, today');
    await expect(third).toContainText('You’re right, that is the leakage current.');
    await expect(page.getByRole('region', { name: 'Marks', exact: true })).toContainText('Total4');
    await shots(page, 'report-recheck-answered');
  });

  test('a low score is met kindly', async ({ page }) => {
    const { server, url } = await open(page, 'ready');
    server.report = { ...card, unmarked: 0, unmarked_marks: 0, marks: 3, items: reportItems.map(i => (i.id === 'q4' ? { ...i, result: 'wrong', marks: 0, points: i.points.map(p => ({ ...p, given: 0 })) } : i)),
      topics: [...card.topics, { topic: 'Rectifiers', marks: 0, of: 8, level: 'weak' }], counts: { right: 1, partly: 1, wrong: 2 } };
    await page.goto(url);
    await expect(page.getByText('Junctions already went well', { exact: false })).toContainText('This was a hard one.');
    await shots(page, 'report-low');
  });

  test('locked until the units are done', async ({ page }) => {
    await open(page, 'locked');
    await expect(page.getByText('One unit is left: Rectifiers.', { exact: false })).toBeVisible({ timeout: 15000 });
    await expect(page.getByRole('link', { name: 'Go to Rectifiers' })).toHaveAttribute('href', /roadmap\?unit=unit%3Au2/);
  });

  test('fits a phone and works from the keyboard', async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 740 });
    const { server } = await open(page);
    await page.getByRole('radio', { name: 'Both ways' }).focus();
    await page.keyboard.press('ArrowDown');
    await expect(page.getByRole('radio', { name: 'From anode to cathode' })).toBeChecked();
    await expect.poll(() => server.answers.q1?.choice).toBe(1);
    const fits = () => page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    expect(await fits()).toBeLessThanOrEqual(0);
    await page.getByRole('button', { name: 'Review and hand in' }).click();
    await expect(page.getByRole('heading', { name: 'Look it over' })).toBeFocused();
    expect(await fits()).toBeLessThanOrEqual(0);
  });
});
