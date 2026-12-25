import { test, expect, type Page } from '@playwright/test';
import { apiPath, loadRun, shots } from './support';

const source = { document_id: 'doc:1', document: 'Diodes.pdf', page: 4, quote: 'A diode conducts in one direction' };
const base = { source, topic: 'Junctions', unit: 'Junction diodes', edited: false, cancelled: false, options: null, correct_index: null, points: null };
const paperItems = () => [
  { ...base, id: 'q1', type: 'mcq', marks: 1, difficulty: 'easy', question: 'Which way does a diode conduct?', answer: 'The depletion layer narrows under forward bias.',
    options: ['Both ways', 'Forward', 'Reverse', 'Neither way'], correct_index: 1 },
  { ...base, id: 'q2', type: 'short_answer', marks: 3, difficulty: 'medium', question: 'Explain why a diode blocks current under reverse bias.', topic: 'Rectifiers', unit: 'Rectifiers',
    answer: 'The outside voltage pulls the carriers away from the junction, so the depletion layer grows and hardly any current flows.',
    points: [{ text: 'Carriers are pulled away from the junction', marks: 1 }, { text: 'The depletion layer gets wider', marks: 1 }, { text: 'Only a small leakage current flows', marks: 1 }] },
  { ...base, id: 'q3', type: 'long_answer', marks: 8, difficulty: 'hard', question: 'Compare a half-wave and a bridge rectifier. Say what each needs, what comes out, and when you would pick it.',
    answer: 'A half-wave rectifier uses one diode and passes one half of each cycle. A bridge uses four and passes both, so its output is smoother and it wastes less.',
    points: [{ text: 'Number of diodes in each', marks: 2 }, { text: 'Which halves of the cycle pass', marks: 2 }, { text: 'Ripple of each', marks: 2 }, { text: 'A sensible case for each', marks: 2 }] },
];

/** The paper as the server would keep it. */
async function setUp(page: Page, state: Record<string, unknown> = {}) {
  const { code } = loadRun().courses[0];
  const calls: { url: string; method: string; body: any }[] = [];
  let paper: any = { status: 'ready', error: null, published: false, locked: false, missing: [], outdated: false, module_no: 1, title: 'Diodes', units: 2, items: paperItems(), ...state };
  const shown = () => {
    const live = paper.items.filter((q: any) => !q.cancelled);
    return { ...paper, questions: live.length, marks: live.reduce((n: number, q: any) => n + q.marks, 0) };
  };
  await page.route(url => url.pathname.startsWith(`/courses/${code}/modules/1/test/paper`), route => {
    const req = route.request();
    const [id, action] = new URL(req.url()).pathname.split('/paper')[1].split('/').slice(1).filter(p => p !== 'questions');
    const body = req.postDataJSON();
    if (req.method() !== 'GET') calls.push({ url: [id, action].filter(Boolean).join('/'), method: req.method(), body });
    const patch = (values: object) => { paper.items = paper.items.map((q: any) => (q.id === id ? { ...q, ...values } : q)); };
    if (req.method() === 'POST' && !id) paper = { ...paper, status: 'making' };
    else if (id === 'publish' || id === 'unpublish') paper = { ...paper, published: id === 'publish' };
    else if (req.method() === 'PUT') patch({ ...body, edited: true, marks: body.points ? body.points.reduce((n: number, p: any) => n + p.marks, 0) : 1 });
    else if (action === 'key') patch(body);
    else if (action === 'cancel') patch({ cancelled: true });
    return route.fulfill({ json: shown() });
  });
  await page.goto(`/faculty/course/${code}/module-test/1`);
  return { calls, code };
}

test.describe('Faculty module test', () => {
  test('read, edit and publish the test', async ({ page }) => {
    const { calls } = await setUp(page);
    await expect(page.getByRole('heading', { name: 'Module 1: Diodes' })).toBeVisible({ timeout: 15000 });
    await expect(page.getByText('3 questions, 12 marks')).toBeVisible();
    await expect(page.getByText('Draft', { exact: true })).toBeVisible();
    await shots(page, 'faculty-paper-draft');

    await page.getByRole('button', { name: /^Edit question 2/ }).click();
    await page.getByRole('spinbutton', { name: 'Marks for point 1' }).fill('2');
    await expect(page.getByText('Worth 4 marks')).toBeVisible();
    await page.getByRole('textbox', { name: 'Marking point 2' }).fill('');
    await expect(page.getByRole('button', { name: 'Save' })).toBeDisabled();
    await shots(page, 'faculty-paper-edit');
    await page.getByRole('textbox', { name: 'Marking point 2' }).fill('The depletion layer grows');
    await page.getByRole('button', { name: 'Save' }).click();
    await expect(page.getByText('3 questions, 13 marks')).toBeVisible();
    expect(calls[0]).toMatchObject({ url: 'q2', method: 'PUT', body: { points: [{ marks: 2 }, { text: 'The depletion layer grows' }, {}], options: null } });

    await page.getByRole('button', { name: 'Publish the test' }).click();
    await expect(page.getByText('Published', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Make all again' }).click();
    await page.getByRole('dialog').getByRole('button', { name: 'Make all again' }).click();
    await expect(page.getByText('A new test is being written.', { exact: false })).toBeVisible();
  });

  test('once students have started only corrections are left', async ({ page }) => {
    const { calls } = await setUp(page, { published: true, locked: true });
    await expect(page.getByText('Students have started this test', { exact: false })).toBeVisible({ timeout: 15000 });
    await expect(page.getByRole('button', { name: /^(Edit|Delete|Replace)/ })).toHaveCount(0);
    await expect(page.getByRole('button', { name: /^Correct the key/ })).toHaveCount(1);
    await page.getByRole('button', { name: /^Correct the key/ }).click();
    await page.getByRole('button', { name: 'Reverse', exact: true }).click();
    await page.getByRole('dialog').getByRole('button', { name: 'Change the key' }).click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await page.getByRole('button', { name: /^Cancel question 3/ }).click();
    await expect(page.getByRole('dialog')).toContainText('worth 4 marks from now on');
    await page.getByRole('dialog').getByRole('button', { name: 'Cancel question' }).click();
    await expect(page.getByText('2 questions, 4 marks')).toBeVisible();
    expect(calls.map(c => c.url)).toEqual(['q1/key', 'q3/cancel']);
    expect(calls[0].body).toEqual({ correct_index: 2 });
    await shots(page, 'faculty-paper-locked');
  });

  test('a course without a test yet, and one that no longer covers every unit', async ({ page }) => {
    await setUp(page, { status: 'none', items: [] });
    await page.getByRole('button', { name: 'Make the test' }).click();
    await expect(page.getByText('The test is being written from your notes.', { exact: false })).toBeVisible();
    await setUp(page, { missing: ['Zener diodes'] });
    await expect(page.getByText('Nothing is asked about Zener diodes', { exact: false })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Publish the test' })).toBeDisabled();
  });

  test('fits a phone', async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 740 });
    await setUp(page);
    await expect(page.getByRole('button', { name: /^Edit question 1/ })).toBeVisible({ timeout: 15000 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  });

  test('read the scripts and answer a recheck', async ({ page }) => {
    const { code } = loadRun().courses[0];
    const now = new Date().toISOString();
    const item = { topic: 'Junctions', difficulty: 'easy', source, blank: false, text: '', choice: null, options: null, correct_index: null, points: null, pace: null, recheck: null, can_recheck: false, changes: [] as object[], ms: 0 };
    const long = 'A half-wave rectifier needs one diode and a bridge needs four. The half-wave one passes only the positive half of every cycle, the bridge turns the negative half around as well.\n\n'
      + 'So the output of the bridge has a pulse in every half cycle and is easier to smooth: the capacitor has less time to run down between two pulses. '.repeat(4);
    let items: any[] = [
      { ...item, ...paperItems()[0], number: 1, result: 'right', marks: 1, of: 1, choice: 1 },
      { ...item, ...paperItems()[1], number: 2, result: 'partly', marks: 1, of: 3, text: 'The depletion layer grows and the leakage current is tiny.',
        points: paperItems()[1].points.map((p, i) => ({ ...p, given: i === 1 ? 1 : 0, evidence: i === 1 ? 'The depletion layer grows' : null })), recheck: { status: 'open', reason: 'I did name the leakage current.' } },
      { ...item, ...paperItems()[2], number: 3, result: 'partly', marks: 6, of: 8, text: long,
        points: paperItems()[2].points.map((p, i) => ({ ...p, given: i === 3 ? 0 : 2, evidence: i === 0 ? 'needs one diode and a bridge needs four' : i === 1 ? 'passes only the positive half of every cycle' : i === 2 ? 'easier to smooth' : null })) },
    ];
    const marks = () => items.reduce((n, i) => n + i.marks, 0);
    const script = () => ({ script: 's1', name: 'Asha Rao', email: 'asha@test.com', script_id: 'test_script:s1', submitted_at: now, marks: marks(), total: 12, unmarked: 0, unmarked_marks: 0, counts: {}, topics: [], items });
    const open = () => items.filter(i => i.recheck?.status === 'open');
    const row = (key: string, name: string, values: object) => ({ script: key, name, email: `${key}@test.com`, started_at: now, submitted_at: now, marks: 9, total: 12, unmarked: 0, rechecks: 0, ...values });
    await setUp(page, { published: true, locked: true });
    let sent: any = null;
    await page.route(u => u.pathname.startsWith(`/courses/${code}/modules/1/test/scripts`), route => {
      const path = new URL(route.request().url()).pathname;
      if (route.request().method() === 'PUT') {
        sent = route.request().postDataJSON();
        items = items.map(i => (path.endsWith(i.id) ? { ...i, marks: 2, points: i.points.map((p: any, n: number) => ({ ...p, given: sent.points[n] })),
          recheck: { ...i.recheck, status: 'answered' }, changes: [{ before: 1, after: 2, note: sent.note, at: now, by: 'E2E faculty' }] } : i));
      }
      return route.fulfill({ json: path.endsWith('/scripts') ? {
        scripts: [row('s1', 'Asha Rao', { marks: marks(), rechecks: open().length }), row('s2', 'Ben Okafor', {}), row('s3', 'Chitra Venkataraman', { unmarked: 1, marks: 4 }), row('s4', 'Dev Malhotra', { marks: 12 }), row('s5', 'Ela Nowak', { submitted_at: null, marks: null })],
        rechecks: open().map(i => ({ script: 's1', name: 'Asha Rao', number: i.number, reason: i.recheck.reason, asked_at: now })) } : script() });
    });
    await page.reload();
    await page.getByRole('tab', { name: 'Scripts 1 to recheck' }).click();
    await expect(page.getByRole('link', { name: /Chitra Venkataraman/ })).toContainText('1 not marked yet');
    await expect(page.getByText('Ela Nowak, since today')).toBeVisible();
    await shots(page, 'faculty-scripts');

    await page.getByRole('link', { name: 'Question 2, Asha Rao' }).click();
    await expect(page.getByRole('heading', { name: 'Asha Rao' })).toBeVisible();
    const second = page.getByRole('article', { name: /^Question 2/ });
    await expect(second).toBeInViewport();
    await expect(second).toContainText('I did name the leakage current.');
    await expect(page.getByRole('article', { name: /^Question 1/ }).getByRole('button')).toHaveCount(0);   // the key decides
    await expect(second.getByRole('button', { name: 'Keep 1 mark' })).toBeEnabled();
    await shots(page, 'faculty-script');
    await second.getByRole('combobox', { name: 'Point 3: Only a small leakage current flows' }).selectOption('1');
    await expect(second.getByText('Together 2 out of 3')).toBeVisible();
    await second.getByRole('textbox', { name: /A note to the student/ }).fill('You did.');
    await second.getByRole('button', { name: 'Give 2 marks' }).click();
    await expect(second).toContainText('Changed from 1 to 2 by E2E faculty, today');
    expect(sent).toEqual({ points: [0, 1, 1], note: 'You did.', seen: 1 });
    await expect(page.getByText('9 out of 12.', { exact: false })).toBeVisible();
    await page.setViewportSize({ width: 360, height: 740 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
    await page.getByRole('link', { name: 'Back to the scripts' }).click();
    await expect(page.getByText('Asked for a recheck')).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  });
});
