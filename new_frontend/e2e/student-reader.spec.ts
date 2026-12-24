import { test, expect, type Page } from '@playwright/test';
import { apiPath, loadRun, makePdf } from './support';

const PASSAGE = 'Notes page 3 says diodes conduct one way.';
const notes = makePdf([1, 2, 3, 4, 5, 6].map(n => (n === 5 ? [] : [`Notes page ${n} says diodes conduct one way.`, 'A second line of text.'])));
const extra = makePdf([1, 2, 3].map(n => [`Extra page ${n} is about transistors.`]));

type Query = { question: string; passage?: { text: string; document: string; page: number } };

/** Notes, a unit and highlights without uploading anything; the tutor's socket is faked too. */
async function setUp(page: Page) {
  const { code } = loadRun().courses[0];
  const questions: Query[] = [];
  let highlights: Record<string, unknown>[] = [];
  const pdf = (body: Buffer) => ({ body, contentType: 'application/pdf' });
  await page.route(apiPath(`/courses/${code}`), async route => {
    const res = await route.fetch();
    await route.fulfill({ json: { ...await res.json(), documents: [
      { name: 'Notes.pdf', file_url: `/pdfs/${code}/notes.pdf` }, { name: 'Extra.pdf', file_url: `/pdfs/${code}/extra.pdf` },
    ] } });
  });
  await page.route(apiPath(`/courses/${code}/units/u1`), route => route.fulfill({ json: {
    id: 'unit:u1', title: 'Diodes', module_no: 1, pages: [
      { document: 'Notes.pdf', file_url: `/pdfs/${code}/notes.pdf`, first: 2, last: 4 },
      { document: 'Extra.pdf', file_url: `/pdfs/${code}/extra.pdf`, first: 1, last: 1 },
    ],
  } }));
  await page.route(apiPath(`/pdfs/${code}/notes.pdf`), route => (
    route.request().headers().authorization ? route.fulfill(pdf(notes)) : route.fulfill({ status: 401, json: { detail: 'Not authenticated' } })));
  await page.route(apiPath(`/pdfs/${code}/extra.pdf`), route => route.fulfill(pdf(extra)));
  await page.route(url => url.pathname.startsWith('/students/me/highlights'), route => {
    const request = route.request();
    if (request.method() === 'POST') {
      const saved = { ...request.postDataJSON(), id: `highlight:${highlights.length + 1}` };
      highlights.push(saved);
      return route.fulfill({ status: 201, json: saved });
    }
    if (request.method() === 'DELETE') {
      highlights = highlights.filter(h => !request.url().endsWith(encodeURIComponent(String(h.id))));
      return route.fulfill({ json: { status: 'deleted' } });
    }
    return route.fulfill({ json: highlights });
  });
  await page.routeWebSocket(url => url.pathname === '/query/ws', ws => {
    ws.onMessage(raw => {
      const msg = JSON.parse(String(raw));
      if (msg.type !== 'query') return;
      questions.push(msg.data);
      for (const reply of [
        { type: 'content', content: 'Current flows ' }, { type: 'content', content: 'in one direction.' },
        { type: 'metadata', verified: true, cited_sources: [{ source_title: 'Notes.pdf', page: 6, file_url: `/pdfs/${code}/notes.pdf` }] },
        { type: 'done', message_id: `e2e-${questions.length}` },
      ]) ws.send(JSON.stringify(reply));
    });
    ws.send(JSON.stringify({ type: 'auth_ok' }));
  });
  return { url: `/student/courses/${code}/read`, code, questions, saved: () => highlights };
}

const sheet = (page: Page, name: string) => page.getByRole('region', { name, exact: true });
const pageBox = (page: Page) => page.getByRole('textbox', { name: /^Page, of/ });
const tutor = (page: Page) => page.getByRole('complementary', { name: 'Tutor' });
const place = (page: Page) => page.getByRole('region', { name: 'Pages', exact: true }).evaluate(el => {
  const top = el.getBoundingClientRect().top;
  const sheet = [...el.querySelectorAll('[data-page]')].map(p => ({ p, box: p.getBoundingClientRect() })).find(({ box }) => box.bottom > top)!;
  return Number(sheet.p.getAttribute('data-page')) + (top - sheet.box.top) / sheet.box.height;
});

async function selectLine(page: Page, text: string) {
  const line = page.getByText(text, { exact: true });
  await expect(line).toBeVisible({ timeout: 15000 });
  const box = (await line.boundingBox())!;
  await page.mouse.move(box.x + 1, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width - 1, box.y + box.height / 2, { steps: 8 });
  await page.mouse.up();
}

test.describe('PDF reader', () => {
  test('a unit shows only its own pages, across documents', async ({ page }) => {
    const { url } = await setUp(page);
    await page.goto(`${url}?unit=u1`);
    await expect(page.getByRole('heading', { name: 'Diodes' })).toBeVisible({ timeout: 15000 });
    await expect(sheet(page, 'Notes.pdf, page 2').getByText('Notes page 2 says diodes conduct one way.')).toBeVisible({ timeout: 15000 });
    await expect(sheet(page, 'Notes.pdf, page 2').locator('canvas')).toBeVisible();
    await expect(page.getByRole('textbox', { name: 'Page, of 4' })).toHaveValue('1');
    await expect(page.getByRole('button', { name: 'Previous page' })).toBeDisabled();

    await pageBox(page).fill('4');
    await pageBox(page).press('Enter');
    await expect(sheet(page, 'Extra.pdf, page 1')).toBeInViewport();
    await expect(page.getByRole('button', { name: 'Next page' })).toBeDisabled();
    await expect(sheet(page, 'Notes.pdf, page 1')).toHaveCount(0);
    await expect(sheet(page, 'Notes.pdf, page 5')).toHaveCount(0);
    await expect(sheet(page, 'Extra.pdf, page 2')).toHaveCount(0);
  });

  test('opens at a page, zooms in place, and a reload comes back to it', async ({ page }) => {
    const { url } = await setUp(page);
    await page.goto(`${url}?doc=Notes.pdf&page=3`);
    await expect(page.getByText(PASSAGE)).toBeInViewport({ timeout: 15000 });
    await expect(pageBox(page)).toHaveValue('3');
    const before = await place(page);
    await page.getByRole('button', { name: 'Zoom in' }).click();
    await expect(page.getByRole('button', { name: /^Zoom 125%/ })).toBeVisible();
    expect(await place(page)).toBeCloseTo(before, 1);

    await page.getByRole('button', { name: 'Next page' }).click();
    await expect(page).toHaveURL(/page=4/);
    await page.reload();
    await expect(page.getByText('Notes page 4 says diodes conduct one way.')).toBeInViewport({ timeout: 15000 });
  });

  test('the tutor answers beside the pages and the reading place is kept', async ({ page }) => {
    const { url, code, questions } = await setUp(page);
    await page.goto(`${url}?doc=Notes.pdf&page=2`);
    await expect(sheet(page, 'Notes.pdf, page 2').locator('canvas')).toBeVisible({ timeout: 15000 });
    await page.getByRole('region', { name: 'Pages', exact: true }).evaluate(el => { el.scrollTop += 300; });
    const before = await place(page);
    const button = page.getByRole('button', { name: 'Tutor', exact: true });
    await button.click();
    await tutor(page).getByRole('textbox', { name: 'Ask a question' }).fill('What is a diode?');
    await tutor(page).getByRole('button', { name: 'Send message' }).click();
    await expect(tutor(page).getByText('Current flows in one direction.')).toBeVisible();
    expect(await place(page)).toBeCloseTo(before, 1);
    expect(questions[0]).toMatchObject({ question: 'What is a diode?', course_code: code });

    // A cited page that is open here is shown here, not in a new tab.
    await tutor(page).getByRole('button', { name: 'Notes.pdf, page 6' }).click();
    await expect(sheet(page, 'Notes.pdf, page 6')).toBeInViewport();

    const cited = await place(page);
    await tutor(page).getByRole('button', { name: 'Close the tutor' }).click();
    await expect(tutor(page)).toBeHidden();
    await expect(button).toBeFocused();
    expect(await place(page)).toBeCloseTo(cited, 1);
    await button.click();
    await expect(tutor(page).getByText('Current flows in one direction.')).toBeVisible();
  });

  test('highlight, ask, reload, delete', async ({ page }) => {
    const { url, questions, saved } = await setUp(page);
    await page.goto(`${url}?doc=Notes.pdf&page=3`);
    await selectLine(page, PASSAGE);
    await page.getByRole('toolbar', { name: 'Selected text' }).getByRole('button', { name: 'Ask' }).click();
    await expect(tutor(page).getByText(PASSAGE)).toBeVisible();
    await expect(tutor(page).getByText('Notes.pdf, page 3')).toBeVisible();
    await expect(tutor(page).getByRole('button', { name: 'Send message' })).toBeEnabled({ timeout: 10000 });
    await tutor(page).getByRole('button', { name: 'Send message' }).click(); // as it is
    await expect(tutor(page).getByText('Current flows in one direction.')).toBeVisible();
    expect(questions).toHaveLength(1);
    expect(questions[0].passage).toEqual({ text: PASSAGE, document: 'Notes.pdf', page: 3 });
    expect(questions[0].question).toBeTruthy();
    await expect(tutor(page).getByRole('button', { name: 'Remove the highlighted text' })).toBeHidden();

    // The next question is about nothing in particular.
    await tutor(page).getByRole('textbox', { name: 'Ask a question' }).fill('Thanks. And a transistor?');
    await tutor(page).getByRole('button', { name: 'Send message' }).click();
    await expect.poll(() => questions.length).toBe(2);
    expect(questions[1].passage).toBeUndefined();

    expect(saved()).toHaveLength(1);
    await page.reload();
    const mark = page.getByRole('button', { name: `Highlight: ${PASSAGE}` });
    await expect(mark).toHaveCount(1, { timeout: 15000 });
    const [marked, line] = [await mark.locator('span').boundingBox(), await page.getByText(PASSAGE).boundingBox()];
    expect(Math.abs(marked!.x - line!.x)).toBeLessThan(4);
    expect(Math.abs(marked!.y - line!.y)).toBeLessThan(4);
    expect(Math.abs(marked!.width - line!.width)).toBeLessThan(8);

    await page.mouse.click(marked!.x + 30, marked!.y + marked!.height / 2);
    await page.getByRole('toolbar', { name: 'Highlight' }).getByRole('button', { name: 'Delete' }).click();
    await expect(mark).toHaveCount(0);
    expect(saved()).toHaveLength(0);
  });

  test('a scanned page says so and still lets the student ask', async ({ page }) => {
    const { url } = await setUp(page);
    await page.goto(`${url}?doc=Notes.pdf&page=5`);
    const message = page.getByText('This page is a scan, so its text can’t be selected.');
    await expect(message).toBeVisible({ timeout: 15000 });
    await page.getByRole('button', { name: 'Ask the tutor' }).click();
    await expect(tutor(page).getByRole('textbox', { name: 'Ask a question' })).toBeEnabled({ timeout: 10000 });
    await tutor(page).getByRole('button', { name: 'Close the tutor' }).click();
    await page.getByRole('button', { name: 'Previous page' }).click();
    await expect(message).toBeHidden();
  });

  test('on a phone the tutor covers the pages and gives them back', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 780 });
    const { url } = await setUp(page);
    await page.goto(`${url}?doc=Notes.pdf&page=3`);
    await expect(page.getByText(PASSAGE)).toBeInViewport({ timeout: 15000 });
    const pages = page.getByRole('region', { name: 'Pages', exact: true });
    expect(await pages.evaluate(el => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
    const before = await place(page);
    await page.getByRole('button', { name: 'Tutor', exact: true }).click();
    const box = (await tutor(page).boundingBox())!;
    expect(box.width).toBeGreaterThan(370);
    expect(box.height).toBeGreaterThan(700);
    await tutor(page).getByRole('button', { name: 'Close the tutor' }).click();
    expect(await place(page)).toBeCloseTo(before, 1);
  });

  test('a document that fails to load can be tried again', async ({ page }) => {
    const { url, code } = await setUp(page);
    let broken = true;
    await page.route(apiPath(`/pdfs/${code}/notes.pdf`), route => (broken ? route.fulfill({ status: 500 }) : route.fallback()));
    await page.goto(`${url}?doc=Notes.pdf`);
    await expect(page.getByRole('alert').filter({ hasText: 'Couldn’t load this document' })).toBeVisible({ timeout: 15000 });
    broken = false;
    await page.getByRole('button', { name: 'Try again' }).click();
    await expect(sheet(page, 'Notes.pdf, page 1').locator('canvas')).toBeVisible();
  });

  test('reading time is reported', async ({ page }) => {
    const { url, code } = await setUp(page);
    const reports: { activity: string; seconds: number; course_code: string }[] = [];
    await page.route(apiPath('/students/me/study-time'), route => {
      reports.push(route.request().postDataJSON());
      return route.fulfill({ json: { added: 0 } });
    });
    await page.clock.install();
    await page.goto(`${url}?doc=Notes.pdf`);
    await page.clock.runFor(1000);
    await expect(sheet(page, 'Notes.pdf, page 1').locator('canvas')).toBeVisible({ timeout: 15000 });
    await page.mouse.move(200, 200);
    await page.clock.runFor(35_000);
    await expect.poll(() => reports.length).toBeGreaterThan(0);
    expect(reports[0]).toMatchObject({ course_code: code, activity: 'reading' });
  });
});
