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

  test('weak topics section renders', async ({ page }) => {
    await expect(page.getByRole('heading', { name: 'Weak topics' })).toBeVisible({ timeout: 10000 });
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
