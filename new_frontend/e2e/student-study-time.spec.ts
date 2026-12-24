import { test, expect, type Page } from '@playwright/test';
import { apiPath, loadRun } from './support';

type Report = { course_code: string; activity: string; seconds: number };

/** Runs the page on a fake clock and collects the study time it reports. */
async function openWithClock(page: Page, path: string) {
  const reports: Report[] = [];
  await page.route(apiPath('/students/me/study-time'), route => {
    reports.push(route.request().postDataJSON());
    return route.fulfill({ json: { added: 0 } });
  });
  await page.clock.install();
  await page.goto(path);
  return { reports, total: () => reports.reduce((sum, r) => sum + r.seconds, 0) };
}

const setHidden = (page: Page, hidden: boolean) => page.evaluate(value => {
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => value });
  document.dispatchEvent(new Event('visibilitychange'));
}, hidden);

test.describe('Study time', () => {
  test('chat time is reported while the student is active, and stops when idle or hidden', async ({ page }) => {
    const [course] = loadRun().courses;
    const { reports, total } = await openWithClock(page, `/student/courses/${course.code}`);
    await expect(page.getByRole('heading', { name: course.name })).toBeVisible({ timeout: 10000 });

    await page.mouse.move(200, 200);
    await page.clock.runFor(35_000);
    await expect.poll(() => reports.length).toBe(1);
    expect(reports[0]).toMatchObject({ course_code: course.code, activity: 'chat', seconds: 30 });

    // Nothing is touched for five more minutes: only the first two count.
    await page.clock.runFor(300_000);
    await setHidden(page, true); // sends what is left
    await expect.poll(total).toBeGreaterThanOrEqual(115);
    expect(total()).toBeLessThanOrEqual(125);

    const before = total();
    await page.clock.runFor(120_000);
    await setHidden(page, false);
    await page.clock.runFor(10_000);
    await setHidden(page, true);
    await expect.poll(() => total() - before).toBeGreaterThanOrEqual(9);
    expect(total() - before).toBeLessThanOrEqual(11);
  });

  test('flashcards count only while a deck is open', async ({ page }) => {
    const [course] = loadRun().courses;
    await page.route(apiPath('/flashcards'), route => route.fulfill({ json: [{ question: 'What is a heap?', answer: 'A tree.' }] }));
    await page.route(apiPath('/flashcards/save'), route => route.fulfill({ json: { id: 'flashcard_set:e2e', status: 'saved' } }));
    const { reports } = await openWithClock(page, `/student/flashcards?course=${course.code}&topic=Heaps`);
    await expect(page.getByRole('button', { name: 'Make deck' })).toBeEnabled({ timeout: 10000 });
    await page.mouse.move(200, 200);
    await page.clock.runFor(40_000);
    expect(reports).toEqual([]);

    await page.getByRole('button', { name: 'Make deck' }).click();
    await expect(page.getByRole('button', { name: /What is a heap\?/ })).toBeVisible();
    await page.clock.runFor(35_000);
    await expect.poll(() => reports).toEqual([{ course_code: course.code, activity: 'flashcards', seconds: 30 }]);
  });
});
