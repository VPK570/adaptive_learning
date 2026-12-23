import { test, expect } from '@playwright/test';
import { apiPath, loadRun } from './support';

test.describe('Student Dashboard', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/student/dashboard');
  });

  test('page loads with greeting and sidebar', async ({ page }) => {
    await expect(page.getByText(/welcome back/i)).toBeVisible({ timeout: 10000 });
    await expect(page.getByText('Vbook LM')).toBeVisible();
    const nav = page.getByRole('navigation', { name: 'Primary' });
    for (const name of ['Home', 'Quiz', 'Flashcards', 'Progress', 'Rewards']) {
      await expect(nav.getByRole('link', { name })).toBeVisible();
    }
  });

  test('the enrolled courses show how much is known, and one can be opened', async ({ page }) => {
    const [first, second] = loadRun().courses;
    const courses = page.getByRole('region', { name: 'Your courses' });
    await expect(courses.getByRole('link')).toHaveCount(2, { timeout: 10000 });
    await expect(courses.getByRole('link', { name: second.name })).toContainText('Not started');
    await courses.getByRole('link', { name: first.name }).click();
    await expect(page).toHaveURL(`/student/courses/${first.code}`);
  });

  test('rewards show the streak and level', async ({ page }) => {
    const rewards = page.getByRole('region', { name: 'Your rewards' });
    await expect(rewards.getByText(/streak/i).first()).toBeVisible({ timeout: 10000 });
    await expect(rewards.getByText(/^Level \d+$/)).toBeVisible();
  });

  test('sidebar nav links navigate correctly', async ({ page }) => {
    await page.getByRole('navigation', { name: 'Primary' }).getByRole('link', { name: 'Quiz' }).click();
    await expect(page).toHaveURL(/\/student\/quiz/);
  });

  test('a failed stats request keeps the courses and can be retried', async ({ page }) => {
    let fail = true;
    await page.route(apiPath('/students/me/stats'), route => (fail
      ? route.fulfill({ status: 500, json: { detail: 'Internal server error' } })
      : route.fallback()));
    await page.reload();
    const courses = page.getByRole('region', { name: 'Your courses' });
    // React Query retries on its own first.
    await expect(courses.getByRole('alert')).toBeVisible({ timeout: 20000 });
    await expect(courses.getByRole('link')).toHaveCount(2);
    await expect(courses.getByText('Not started')).toHaveCount(0); // unknown isn't zero
    fail = false;
    await courses.getByRole('button', { name: 'Try again' }).click();
    await expect(courses.getByRole('alert')).toBeHidden();
    await expect(courses.getByText('Not started')).toHaveCount(2);
  });
});
