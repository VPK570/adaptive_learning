import { test, expect, type Page } from '@playwright/test';
import { apiPath, loadRun, pickCourseAndTypeTopic } from './support';

const topic = (topic_name: string, order_index: number) => ({
  topic_name, order_index, module_no: null, subtopics: [], prerequisites: [], learning_objectives: [],
});

/** The run's courses have no curriculum, so give each its own topic list. */
async function mockTopics(page: Page) {
  const [first, second] = loadRun().courses;
  await page.route(apiPath(`/courses/${first.code}/topics`), route =>
    route.fulfill({ json: [topic('Sorting', 0), topic('Graph Search', 1)] }));
  await page.route(apiPath(`/courses/${second.code}/topics`), route =>
    route.fulfill({ json: [topic('Set Theory', 0)] }));
}

test.describe('Student Quiz', () => {
  test.beforeEach(async ({ page }) => {
    await mockTopics(page);
    await page.goto('/student/quiz');
  });

  test('config screen renders with all controls', async ({ page }) => {
    await expect(page.getByRole('heading', { name: 'Quiz', level: 1 })).toBeVisible({ timeout: 10000 });
    for (const { name } of loadRun().courses) await expect(page.getByText(name)).toBeVisible();
    await expect(page.getByRole('group', { name: 'Questions' })).toBeVisible();
    await expect(page.getByRole('combobox', { name: 'Topic' })).toBeVisible();
    await expect(page.getByRole('group', { name: 'Difficulty (Bloom’s levels)' })).toBeVisible();
  });

  test('selecting a course updates the topic list', async ({ page }) => {
    const [first, second] = loadRun().courses;
    const box = page.getByRole('combobox', { name: 'Topic' });
    const options = page.getByRole('listbox', { name: 'Topic' }).getByRole('option');

    await page.getByText(first.name).click();
    await expect(page.getByRole('radio', { name: first.name })).toBeChecked();
    await box.click();
    await expect(options).toHaveText(['Any topic (whole course)', 'Sorting', 'Graph Search']);
    await options.filter({ hasText: 'Sorting' }).click();
    await expect(box).toHaveValue('Sorting');

    await page.getByText(second.name).click();
    await expect(page.getByRole('radio', { name: second.name })).toBeChecked();
    await expect(box).toHaveValue(''); // the old course's topic is dropped
    await box.click();
    await expect(options).toHaveText(['Any topic (whole course)', 'Set Theory']);
  });

  test('topic can be picked with the keyboard', async ({ page }) => {
    await page.getByText(loadRun().courses[0].name).click();
    const box = page.getByRole('combobox', { name: 'Topic' });
    await box.pressSequentially('graph');
    await expect(page.getByRole('option', { name: 'Graph Search' })).toBeVisible();
    await box.press('Enter');
    await expect(box).toHaveValue('Graph Search');
    await expect(box).toHaveAttribute('aria-expanded', 'false');
  });

  test('blooms level pills toggle', async ({ page }) => {
    const pill = page.getByRole('button', { name: 'Remember' });
    await expect(pill).toBeVisible();
    await page.waitForLoadState('networkidle'); // weaker levels are pre-selected once analytics load
    const before = await pill.getAttribute('aria-pressed');
    await pill.click();
    await expect(pill).toHaveAttribute('aria-pressed', before === 'true' ? 'false' : 'true');
    await pill.click();
    await expect(pill).toHaveAttribute('aria-pressed', before);
  });

  test('performance history section renders', async ({ page }) => {
    await page.route(apiPath('/quiz/saved'), route => route.fulfill({ json: [{
      id: 'e2e-saved', course_code: loadRun().courses[0].code, topic: 'Sorting', score: 3, total: 4,
      question_count: 4, bloom_levels: [], created_at: '2026-01-15T10:00:00Z',
    }] }));
    await page.reload();
    await expect(page.getByText('Past quizzes')).toBeVisible({ timeout: 10000 });
    await expect(page.getByText(/^3 of 4 correct/)).toBeVisible();
    await expect(page.getByRole('button', { name: 'Retake Sorting' })).toBeEnabled();
  });

  test('generate button exists', async ({ page }) => {
    await expect(page.getByRole('button', { name: 'Start quiz' })).toBeEnabled();
  });

  test('quiz can be taken to the end and its results are saved', async ({ page }) => {
    const [course] = loadRun().courses;
    const questions = [
      { question: 'Which sort is stable?', options: ['Merge sort', 'Heap sort', 'Quick sort', 'Shell sort'], bloom_level: 1 },
      { question: 'Best case of bubble sort?', options: ['Quadratic', 'Linear', 'Constant', 'Cubic'], bloom_level: 2 },
    ];
    const key = [0, 1];
    const graded: object[] = [];
    await page.route(apiPath('/quiz'), async (route) => {
      expect(route.request().postDataJSON()).toMatchObject({ course_code: course.code, topic: 'Sorting', count: 10 });
      await route.fulfill({ json: { quiz_id: 'e2e-quiz', topic: 'Sorting', adaptive: false, questions } });
    });
    await page.route(apiPath('/quiz/answer'), async (route) => {
      const { q_index, answer_index } = route.request().postDataJSON();
      const result = {
        user_answer_index: answer_index, is_correct: answer_index === key[q_index],
        correct_index: key[q_index], explanation: `Explanation ${q_index + 1}`,
      };
      graded[q_index] = { ...questions[q_index], ...result };
      await route.fulfill({ json: { q_index, ...result } });
    });
    let saved: { quiz_id?: string } | undefined;
    await page.route(apiPath('/quiz/save'), async (route) => {
      saved = route.request().postDataJSON();
      await route.fulfill({ json: { id: 'e2e-saved', status: 'saved', score: 1, total: 2, questions: graded } });
    });

    await page.getByText(course.name).click();
    await page.getByRole('combobox', { name: 'Topic' }).fill('Sorting');
    await page.keyboard.press('Tab');
    await page.getByRole('button', { name: 'Start quiz' }).click();

    await expect(page.getByText('Question 1 of 2')).toBeVisible();
    await page.getByRole('button', { name: 'Merge sort' }).click();
    await expect(page.getByText('Your answer, correct')).toBeVisible();
    await expect(page.getByText('Explanation 1')).toBeVisible();
    await page.getByRole('button', { name: 'Next question' }).click();

    await expect(page.getByText('Question 2 of 2')).toBeVisible();
    await page.keyboard.press('a'); // Quadratic
    await expect(page.getByRole('button', { name: /Quadratic/ })).toContainText('Your answer');
    await expect(page.getByRole('button', { name: /Linear/ })).toContainText('Correct answer');
    await page.getByRole('button', { name: 'See results' }).click();

    await expect(page.getByRole('heading', { name: '1 of 2 correct' })).toBeVisible();
    await expect(page.getByText(/^Results saved\./)).toBeVisible();
    await expect(page.getByRole('button', { name: 'Retake this quiz' })).toBeEnabled();
    expect(saved?.quiz_id).toBe('e2e-quiz');
  });

  test('a topic typed while the course is still switching is kept', async ({ page }) => {
    const { courses } = loadRun();
    const radio = (name: string) => page.getByRole('radio', { name });
    await expect(page.getByRole('radio', { checked: true })).toBeAttached();
    const other = (await radio(courses[0].name).isChecked()) ? courses[1] : courses[0];
    const topicBox = page.locator('#quiz-topic');
    await pickCourseAndTypeTopic(page, other.code, '#quiz-topic', 'My own topic');
    await expect(page).toHaveURL(new RegExp(`course=${other.code}`));
    await expect(radio(other.name)).toBeChecked();
    await expect(topicBox).toHaveValue('My own topic');
  });
});
