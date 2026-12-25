import { test, expect, type Page } from '@playwright/test';
import { apiPath, loadRun, makePdf, shots } from './support';

const notes = makePdf([['Diodes conduct one way.'], ['A second page.']]);
type State = 'done' | 'open' | 'locked';
const steps = (read: State, flashcards: State, quiz: State) => ({ read, flashcards, quiz });

/** Two modules; module 1 is CAT1, the other exams aren't confirmed. Reading the first unit can be finished. */
async function setUp(page: Page) {
  const { code } = loadRun().courses[0];
  let read = false;
  const roadmap = () => ({
    rewards: { xp_total: read ? 1210 : 1200, streak_days: read ? 7 : 6, active_today: read },
    exams: [{ name: 'CAT1', modules: [1], confirmed: true }, { name: 'CAT2', modules: [], confirmed: false }, { name: 'FAT', modules: [], confirmed: false }],
    modules: [
      { module_no: 1, title: 'Diodes', percent: read ? 17 : 0, units: [
        { id: 'unit:u1', title: 'Junctions', topics: ['Junctions'], steps: read ? steps('done', 'open', 'locked') : steps('open', 'locked', 'locked') },
        { id: 'unit:u2', title: 'Rectifiers', topics: ['Rectifiers'], steps: steps('locked', 'locked', 'locked') },
      ] },
      { module_no: 2, title: 'Transistors', percent: 0, units: [
        { id: 'unit:u3', title: 'BJT', topics: ['BJT'], steps: steps('open', 'locked', 'locked') },
      ] },
    ],
  });
  await page.route(apiPath(`/courses/${code}/roadmap`), route => route.fulfill({ json: roadmap() }));
  await page.route(apiPath(`/courses/${code}/units/unit%3Au1`), route => route.fulfill({ json: {
    id: 'unit:u1', title: 'Junctions', module_no: 1, read, pages: [{ document: 'Notes.pdf', file_url: `/pdfs/${code}/notes.pdf`, first: 1, last: 2 }],
  } }));
  await page.route(apiPath(`/courses/${code}/units/unit%3Au1/read`), route => {
    read = true;
    return route.fulfill({ json: { ...roadmap(), step_reward: { step: 'read', xp_awarded: 10, xp_total: 1210, level: 4, streak_days: 7, new_badges: [], duplicate: false, capped: false } } });
  });
  await page.route(apiPath(`/pdfs/${code}/notes.pdf`), route => route.fulfill({ body: notes, contentType: 'application/pdf' }));
  return `/student/courses/${code}/roadmap`;
}

const unit = (page: Page, title: string) => page.getByRole('listitem').filter({ has: page.getByRole('heading', { level: 3, name: title }) });

test.describe('Exam roadmap', () => {
  test('from the roadmap to the PDF and back, and the flashcards unlock', async ({ page }) => {
    const url = await setUp(page);
    await page.goto(`${url}?exam=CAT1`);
    const first = unit(page, 'Junctions');
    await expect(first.getByText('Flashcards, locked')).toBeVisible({ timeout: 15000 });
    await expect(first.getByRole('link')).toHaveCount(1);
    await expect(unit(page, 'Rectifiers').getByRole('link')).toHaveCount(0);

    // With the keyboard only.
    await first.getByRole('link', { name: 'Read' }).focus();
    await page.keyboard.press('Enter');
    await expect(page.getByText('Diodes conduct one way.')).toBeVisible({ timeout: 20000 });
    await page.getByRole('button', { name: 'Done reading' }).click();

    await expect(page).toHaveURL(/\/roadmap\?exam=CAT1&unit=unit%3Au1$/);
    await expect(first.getByRole('link', { name: 'Flashcards' })).toBeFocused();
    await expect(first.getByRole('link', { name: 'Read, done' })).toBeVisible();
    await expect(page.getByText('17% done')).toBeVisible();
    // What it earned, once.
    await expect(first.getByText('10 XP for reading this unit')).toBeVisible();
    await expect(page.getByText('1,210 XP earned')).toBeVisible();
    await expect(page.getByText('7-day streak')).toBeVisible();
    await shots(page, 'step-reward-roadmap');

    // Reading it again doesn't ask again, and goes back to the same roadmap.
    await first.getByRole('link', { name: 'Read, done' }).click();
    await expect(page.getByText('Diodes conduct one way.')).toBeVisible({ timeout: 20000 });
    await expect(page.getByRole('button', { name: 'Done reading' })).toHaveCount(0);
    await page.getByRole('link', { name: 'Back to the roadmap' }).click();
    await expect(page).toHaveURL(/\/roadmap\?exam=CAT1&unit=/);
    await expect(page.getByText('7-day streak')).toBeVisible();
    await expect(page.getByText('10 XP for reading')).toHaveCount(0);
  });

  test('an unconfirmed exam points to the roadmap by module', async ({ page }) => {
    const url = await setUp(page);
    await page.goto(url);
    await expect(unit(page, 'BJT')).toBeVisible({ timeout: 15000 });
    await page.getByRole('button', { name: 'CAT1' }).click();
    await expect(unit(page, 'BJT')).toHaveCount(0);
    await expect(unit(page, 'Module test')).toContainText('Locked');
    await page.getByRole('button', { name: 'CAT2' }).click();
    await expect(page.getByText('The portions for CAT2 aren’t confirmed yet')).toBeVisible();
    await page.getByRole('button', { name: 'See the roadmap by module' }).click();
    await expect(unit(page, 'Junctions')).toBeVisible();
    await expect(unit(page, 'BJT')).toBeVisible();
  });

  test('fits a phone', async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 740 });
    await page.goto(await setUp(page));
    await expect(unit(page, 'Rectifiers')).toBeVisible({ timeout: 15000 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  });
});
