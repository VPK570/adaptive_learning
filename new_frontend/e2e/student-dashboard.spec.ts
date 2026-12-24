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

  test('do next puts overdue reviews first and links to the right place', async ({ page }) => {
    const [first, second] = loadRun().courses;
    const item = { bloom_levels: [2, 3], mastery: 0.4 };
    const plans: Record<string, object[]> = {
      [first.code]: [
        { ...item, type: 'learn', topic: 'Heaps', reason: 'New topic you’re ready for.', action: 'chat' },
        { ...item, type: 'mistakes', topic: 'Tries', reason: 'You got 2 questions wrong on this recently.', action: 'flashcards' },
      ],
      [second.code]: [
        { ...item, type: 'review', topic: 'Set theory', reason: 'Review is due today.', action: 'quiz', overdue_days: 0.2 },
      ],
    };
    await page.route(apiPath('/students/me/study-plan'), (route) => {
      const code = new URL(route.request().url()).searchParams.get('course_code')!;
      return route.fulfill({ json: { course_code: code, items: plans[code] } });
    });
    await page.reload();
    const next = page.getByRole('region', { name: 'Do next' });
    await expect(next.getByRole('listitem')).toHaveCount(3, { timeout: 10000 });
    await expect(next.getByRole('listitem').first()).toContainText('Set theory');
    await expect(next.getByRole('link', { name: 'Ask the tutor: Heaps' })).toHaveAttribute('href', new RegExp(`/student/courses/${first.code}\\?ask=`));
    await expect(next.getByRole('link', { name: 'Make flashcards: Tries' })).toHaveAttribute('href', /\/student\/flashcards\?.*topic=Tries/);

    await next.getByRole('link', { name: 'Practise: Set theory' }).click();
    await expect(page).toHaveURL(/\/student\/quiz\?/);
    await expect(page.getByRole('combobox', { name: 'Topic' })).toHaveValue('Set theory');
    for (const [name, on] of [['Remember', 'false'], ['Understand', 'true'], ['Apply', 'true']]) {
      await expect(page.getByRole('button', { name, exact: true })).toHaveAttribute('aria-pressed', on);
    }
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
