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
    const { courses: [first, second], faculty } = loadRun();
    const courses = page.getByRole('region', { name: 'Your courses' });
    await expect(courses.getByRole('link')).toHaveCount(2, { timeout: 10000 });
    await expect(courses.getByRole('link', { name: second.name })).toContainText('Not started');
    await expect(courses.getByRole('link', { name: second.name })).toContainText(`Taught by ${faculty.name}`);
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

  test('this week and rewards show the streak and level', async ({ page }) => {
    const week = page.getByRole('region', { name: 'This week' });
    await expect(week.getByText(/streak/i).first()).toBeVisible({ timeout: 10000 });
    await expect(week.getByRole('img', { name: /Studied on \d+ days? this week/ })).toBeVisible();
    const rewards = page.getByRole('region', { name: 'Your rewards' });
    await expect(rewards.getByText(/^Level \d+$/)).toBeVisible();
  });

  test('a question typed at home is waiting in the tutor', async ({ page }) => {
    const { code } = loadRun().courses[1];
    const ask = page.getByRole('form', { name: 'Ask the tutor' });
    await ask.getByLabel('Course to ask about').selectOption(code);
    await ask.getByLabel('Your question').fill('Why do heaps need sifting?');
    await ask.getByRole('button', { name: 'Ask the tutor' }).click();
    await expect(page).toHaveURL(new RegExp(`/student/courses/${code}`));
    await expect(page.getByRole('textbox', { name: 'Ask a question' })).toHaveValue('Why do heaps need sifting?');
  });

  test('an unfinished quiz can be continued', async ({ page }) => {
    await page.route(apiPath('/quiz/open'), route => {
      const code = new URL(route.request().url()).searchParams.get('course')!;
      return route.fulfill({ json: { quiz_id: 'quiz_draft:x', course_code: code, topic: 'Graphs', adaptive: false, answered: 2, total: 5 } });
    });
    await page.reload();
    const next = page.getByRole('region', { name: 'Do next' });
    await expect(next.getByText('Unfinished quiz, 2 of 5 answered.')).toBeVisible({ timeout: 10000 });
    await expect(next.getByRole('link', { name: 'Continue quiz' })).toHaveAttribute('href', /quiz=quiz_draft%3Ax/);
  });

  test('Ctrl+K finds pages and courses from the keyboard', async ({ page }) => {
    const [course] = loadRun().courses;
    await expect(page.getByRole('region', { name: 'Your courses' }).getByRole('link')).toHaveCount(2, { timeout: 10000 });
    await page.keyboard.press('Control+k');
    const box = page.getByRole('combobox', { name: /Find a page/ });
    await expect(box).toBeFocused();
    await box.fill('rew');
    await expect(page.getByRole('option', { name: 'Rewards' })).toHaveAttribute('aria-selected', 'true');
    await page.keyboard.press('Escape');
    await expect(box).toBeHidden();
    await page.getByRole('button', { name: /Go to/ }).click();
    await box.fill(course.code);
    await expect(page.getByRole('dialog', { name: 'Go to' }).getByRole('option').first()).toContainText(course.name);
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(new RegExp(`/student/courses/${course.code}`));
    await expect(box).toBeHidden();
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
