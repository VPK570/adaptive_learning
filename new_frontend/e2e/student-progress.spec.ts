import { test, expect } from '@playwright/test';
import { apiPath, loadRun } from './support';

test.describe('Student Progress', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/student/progress');
  });

  test('page renders with its totals', async ({ page }) => {
    await expect(page.getByRole('heading', { name: 'Progress', level: 1 })).toBeVisible({ timeout: 10000 });
    await expect(page.getByText(/quizzes/).first()).toBeVisible();
    for (const { name } of loadRun().courses) await expect(page.getByRole('radio', { name })).toBeAttached();
  });

  test('kinds of question and activity are shown', async ({ page }) => {
    await page.route(apiPath('/analytics/me'), route => route.fulfill({ json: { bloom_mastery: { 1: 0.8, 3: 0.25 } } }));
    await page.reload();
    const levels = page.getByRole('region', { name: 'By kind of question' });
    await expect(levels.getByRole('progressbar', { name: 'Apply questions' })).toHaveAttribute('aria-valuenow', '25', { timeout: 10000 });
    await expect(levels.getByRole('link', { name: 'Apply' })).toHaveAttribute('href', /level=3/);
    await expect(levels.getByText('New')).toHaveCount(4);
    await expect(page.getByRole('img', { name: /Studied on \d+ days? in the last 12 weeks/ })).toBeVisible();
  });

  test('the study plan says why each step matters', async ({ page }) => {
    await page.route(apiPath('/students/me/study-plan'), route => route.fulfill({ json: { course_code: 'X', items: [
      { type: 'level', topic: 'Heaps', reason: '“Apply” questions are your weakest kind.', action: 'quiz', bloom_levels: [3], mastery: 0.5 },
    ] } }));
    await page.reload();
    await expect(page.getByRole('heading', { name: 'Do next' })).toBeVisible({ timeout: 10000 });
    await expect(page.getByText('“Apply” questions are your weakest kind.')).toBeVisible();
    await expect(page.getByRole('link', { name: 'Practise: Heaps' })).toHaveAttribute('href', /level=3/);
  });
});
