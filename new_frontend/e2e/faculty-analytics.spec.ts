import { test, expect } from '@playwright/test';
import { apiPath, loadRun } from './support';

test.describe('Faculty Analytics', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/faculty/analytics');
  });

  test('page renders with title', async ({ page }) => {
    await expect(page.getByRole('heading', { name: 'Analytics', level: 1 })).toBeVisible({ timeout: 15000 });
    await expect(page.getByText(/Questions are anonymous/)).toBeVisible();
  });

  test('course selector works', async ({ page }) => {
    const { courses } = loadRun();
    for (const { code, name } of courses) {
      const radio = page.getByRole('radio', { name });
      await radio.check({ force: true, timeout: 15000 });
      await expect(radio).toBeChecked();
      await expect(page).toHaveURL(new RegExp(`course=${code}`));
    }
  });

  test('questions are charted per day, with the numbers in a table', async ({ page }) => {
    const { name } = loadRun().courses[0];
    const day = (ago: number) => new Date(Date.now() - ago * 86_400_000).toISOString().slice(0, 10);
    await page.route(apiPath('/analytics'), route => route.fulfill({ json: {
      questions_per_day: { [day(1)]: 4, [day(2)]: 2, [day(20)]: 5 }, weak_topics: ['Heaps'], suggested_revision: ['Tries'],
      top_questions: [{ question: 'What is a heap?', count: 3 }], recent_questions: [],
      topic_coverage: [{ topic_name: 'Sorting', module_no: 1, status: 'covered', chunk_count: 3 }],
    } }));
    await page.reload();
    await page.getByRole('radio', { name }).check({ force: true });
    await expect(page.getByRole('heading', { name: '6 questions in 7 days' })).toBeVisible();
    await page.getByRole('group', { name: 'Period' }).getByRole('button', { name: '30 days' }).click();
    await expect(page.getByRole('heading', { name: '11 questions in 30 days' })).toBeVisible();
    await page.getByText('See the numbers').click();
    await expect(page.getByRole('row').filter({ has: page.getByRole('cell', { name: '5', exact: true }) })).toBeVisible();
    const gaps = page.getByRole('region', { name: 'Topics with no notes' });
    await expect(gaps.getByRole('listitem').filter({ hasText: 'Heaps' })).toContainText('Students are asking');
    await expect(gaps.getByRole('listitem').filter({ hasText: 'Tries' })).not.toContainText('Students are asking');
  });

  test('what the class knows is shown as averages, weakest first', async ({ page }) => {
    await page.route(apiPath('/analytics/mastery'), route => route.fulfill({ json: {
      course_code: 'X', students: 12, practising: 9, min_students: 3, hidden_topics: 2, bloom_mastery: { 1: 0.7, 2: 0.4 },
      topics: [{ topic: 'Heaps', module_no: 1, students: 5, mastery: 0.31 }, { topic: 'Sorting', module_no: 1, students: 9, mastery: 0.8 }],
    } }));
    await page.reload();
    const known = page.getByRole('region', { name: 'What the class knows' });
    await expect(known.getByRole('listitem').first()).toContainText('Heaps', { timeout: 15000 });
    await expect(known.getByRole('listitem').first()).toContainText('31%, 5 students');
    await expect(known.getByText(/2 more topics are not shown yet/)).toBeVisible();
  });

  test('period toggle switches', async ({ page }) => {
    const period = page.getByRole('group', { name: 'Period' });
    const week = period.getByRole('button', { name: '7 days' });
    const month = period.getByRole('button', { name: '30 days' });
    await expect(week).toBeVisible({ timeout: 15000 });
    await month.click();
    await expect(month).toHaveAttribute('aria-pressed', 'true');
    await expect(week).toHaveAttribute('aria-pressed', 'false');
    await week.click();
    await expect(week).toHaveAttribute('aria-pressed', 'true');
  });

  test('recent questions table renders', async ({ page }) => {
    await expect(page.getByRole('heading', { name: 'Recent questions' })).toBeVisible({ timeout: 15000 });
    for (const name of ['Asked', 'Question', 'Scope']) {
      await expect(page.getByRole('columnheader', { name, exact: true })).toBeVisible();
    }
    await expect(page.getByRole('cell', { name: 'No questions yet.' })).toBeVisible();
  });

  for (const name of ['0 questions in 7 days', 'Topics with no notes', 'Asked most often', 'Syllabus coverage', 'Were the answers helpful?']) {
    test(`${name} section renders`, async ({ page }) => {
      await expect(page.getByRole('heading', { name })).toBeVisible({ timeout: 15000 });
    });
  }
});
