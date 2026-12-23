import { test, expect } from '@playwright/test';
import { loadRun } from './support';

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
});
