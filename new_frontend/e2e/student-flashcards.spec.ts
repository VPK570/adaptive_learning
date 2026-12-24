import { test, expect } from '@playwright/test';
import { apiPath, loadRun, pickCourseAndTypeTopic } from './support';

test.describe('Student Flashcards', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/student/flashcards');
  });

  test('config screen renders', async ({ page }) => {
    await expect(page.getByRole('heading', { name: 'Flashcards' })).toBeVisible({ timeout: 10000 });
    await expect(page.getByRole('radiogroup', { name: 'Course' })).toBeVisible();
    await expect(page.getByRole('combobox', { name: 'Topic' })).toBeVisible();
    await expect(page.getByRole('group', { name: 'Cards' })).toBeVisible();
    await expect(page.getByLabel('Difficulty (Bloom’s level)')).toBeVisible();
  });

  test('card count increment works', async ({ page }) => {
    const counter = page.getByRole('group', { name: 'Cards' });
    await expect(counter.getByText('15', { exact: true })).toBeVisible();
    await counter.getByRole('button', { name: 'More cards' }).click();
    await expect(counter.getByText('16', { exact: true })).toBeVisible();
    await counter.getByRole('button', { name: 'Fewer cards' }).click();
    await expect(counter.getByText('15', { exact: true })).toBeVisible();
  });

  test('course selector lists the enrolled courses', async ({ page }) => {
    const { courses } = loadRun();
    await expect(page.getByRole('radio')).toHaveCount(courses.length);
    for (const { name } of courses) await expect(page.getByRole('radio', { name })).toHaveCount(1);
  });

  test('history panel shows empty state', async ({ page }) => {
    await expect(page.getByText('Your decks')).toBeVisible({ timeout: 10000 });
    await expect(page.getByText(/^No decks for this course yet/)).toBeVisible();
  });

  test('generate button exists', async ({ page }) => {
    await expect(page.getByRole('button', { name: 'Make deck' })).toBeEnabled();
  });

  test('generated deck can be studied to the end', async ({ page }) => {
    const [course] = loadRun().courses;
    const ratings: string[] = [];
    await page.route(apiPath('/flashcards'), async (route) => {
      expect(route.request().postDataJSON()).toMatchObject({ course_code: course.code, topic: 'Heaps', count: 15 });
      await route.fulfill({ json: [
        { question: 'What is a heap?', answer: 'A partially ordered tree.' },
        { question: 'Cost of a push?', answer: 'Logarithmic time.' },
      ] });
    });
    await page.route(apiPath('/flashcards/save'), route => route.fulfill({ json: { id: 'e2e-set', status: 'saved' } }));
    await page.route(apiPath('/flashcards/saved/e2e-set/review'), async (route) => {
      const { card_index, rating, session_id } = route.request().postDataJSON();
      ratings[card_index] = rating;
      await route.fulfill({ json: { card_index, rating, session_id, recorded: true } });
    });
    let recorded: { known_count: number; total: number; results: boolean[] } | undefined;
    await page.route(apiPath('/flashcards/saved/e2e-set/record'), async (route) => {
      recorded = route.request().postDataJSON();
      await route.fulfill({ json: { id: 'e2e-set', times_studied: 1, best_recall: 50, last_recall: 50, status: 'ok' } });
    });

    await page.getByRole('radio', { name: course.name }).check({ force: true });
    await page.getByRole('combobox', { name: 'Topic' }).fill('Heaps');
    await page.keyboard.press('Tab');
    await page.getByRole('button', { name: 'Make deck' }).click();

    await expect(page.getByText('Card 1 of 2')).toBeVisible();
    const card = page.locator('[data-flashcard]');
    const gotIt = page.getByRole('button', { name: 'Got it' });
    await expect(card).toContainText('What is a heap?');
    await expect(gotIt).toBeHidden(); // no rating before the answer is seen
    await card.click();
    await expect(card).toHaveAttribute('aria-pressed', 'true');
    await gotIt.click();

    await expect(page.getByText('Card 2 of 2')).toBeVisible();
    await expect(card).toHaveAttribute('aria-pressed', 'false');
    await card.press('Space');
    await page.getByRole('button', { name: 'Still learning' }).click();

    await expect(page.getByRole('heading', { name: 'You knew 1 of 2' })).toBeVisible();
    await expect(page.getByText('Progress saved.')).toBeVisible();
    expect(ratings).toEqual(['good', 'again']);
    expect(recorded).toMatchObject({ known_count: 1, total: 2, results: [true, false] });

    // Only the missed card comes back, under its own index, and the deck's totals are left alone.
    recorded = undefined;
    await page.getByRole('button', { name: 'Practise the one you missed' }).click();
    await expect(page.getByText('Card 1 of 1')).toBeVisible();
    await expect(card).toContainText('Cost of a push?');
    await card.press('Space');
    await gotIt.click();
    await expect(page.getByRole('heading', { name: 'You knew 1 of 1' })).toBeVisible();
    await expect(page.getByText('Progress saved.')).toBeVisible();
    expect(ratings).toEqual(['good', 'good']);
    expect(recorded).toBeUndefined();
  });

  test('a topic typed while the course is still switching is kept', async ({ page }) => {
    const { courses } = loadRun();
    const radio = (name: string) => page.getByRole('radio', { name });
    await expect(page.getByRole('radio', { checked: true })).toBeAttached();
    const other = (await radio(courses[0].name).isChecked()) ? courses[1] : courses[0];
    await pickCourseAndTypeTopic(page, other.code, '#fc-topic', 'My own topic');
    await expect(page).toHaveURL(new RegExp(`course=${other.code}`));
    await expect(radio(other.name)).toBeChecked();
    await expect(page.locator('#fc-topic')).toHaveValue('My own topic');
  });
});
