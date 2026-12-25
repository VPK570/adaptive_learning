import { test, expect, type Page } from '@playwright/test';
import { apiPath, loadRun, shots } from './support';

const UNIT = 'unit:u1';
const course = () => loadRun().courses[0].code;
const path = (rest: string) => apiPath(`/courses/${course()}/units/unit%3Au1/${rest}`);

/** Reports as the server keeps them: one per item. */
async function takeReports(page: Page, answer: 'sent' | 'fixed' = 'sent') {
  const sent: { item: string; body: unknown }[] = [];
  await page.route(apiPath(`/courses/${course()}/reports/mine`), route => route.fulfill({ json: sent.map(s => s.item) }));
  await page.route(url => url.pathname.startsWith(`/courses/${course()}/items/`), route => {
    if (answer === 'sent') sent.push({ item: decodeURIComponent(route.request().url().split('/').at(-2)!), body: route.request().postDataJSON() });
    return route.fulfill({ json: { status: answer } });
  });
  return sent;
}

test.use({ actionTimeout: 30_000 });

test.describe('Reporting a card or question', () => {
  test('a card, with the keyboard, and the card stays where it was', async ({ page }) => {
    const sent = await takeReports(page);
    const rated: unknown[] = [];
    const card = (n: number) => ({ item_id: `unit_item:c${n}`, rev: n, question: `Question ${n}?`, answer: `Answer ${n}`, from_unit: null, source: null });
    let cards = [card(1), card(2)];
    const state = (results: boolean[] = []) => ({ status: 'ready', unit: { id: UNIT, title: 'Junctions' }, lap: 0, round: 1, redo: false, cards, results, wrong: 0, round_2: null, finished: false, scoreboard: null, step_reward: null });
    await page.route(path('flashcards'), route => route.fulfill({ json: state() }));
    await page.route(path('flashcards/rate'), route => {
      rated.push(route.request().postDataJSON());
      cards = [{ ...card(1), rev: 9, question: 'Corrected question?' }, card(2)];
      return route.fulfill({ json: { ...state(), rewards: null } });
    });
    await page.goto(`/student/courses/${course()}/flashcards?unit=${encodeURIComponent(UNIT)}`);
    const button = page.getByRole('button', { name: 'Report this card' });
    await button.focus({ timeout: 15000 });
    await page.keyboard.press('Enter');
    const slip = page.getByRole('dialog', { name: 'What’s wrong with this card?' });
    await expect(slip.getByRole('button', { name: 'Send report' })).toBeDisabled();
    await expect(slip.getByRole('radio', { name: 'More than one answer is right' })).toHaveCount(0);
    await slip.getByRole('radio', { name: 'Something else' }).check();
    await expect(slip.getByRole('button', { name: 'Send report' })).toBeDisabled();
    await slip.getByRole('textbox').fill('');
    await page.keyboard.type('It is cut off ');
    await expect(slip.getByRole('textbox')).toHaveValue('It is cut off ');
    await expect(slip.getByText('Not signed.')).toBeVisible();
    await shots(page, 'report-slip');
    await slip.getByRole('button', { name: 'Send report' }).click();
    await expect(page.getByText('Report sent')).toBeVisible();
    await expect(slip).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Reported' })).toHaveAttribute('aria-disabled', 'true');
    expect(sent).toEqual([{ item: 'unit_item:c1', body: { reason: 'other', note: 'It is cut off' } }]);
    // Typing turned no card.
    await expect(page.getByText('Round 1. Card 1 of 2')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Got it' })).toHaveCount(0);

    // Faculty correct it before the student rates it: they see the new one instead.
    await page.getByRole('button', { name: 'Show answer' }).click();
    await page.getByRole('button', { name: 'Got it' }).click();
    await expect(page.getByText('Your faculty has just changed this card, so it’s asked again')).toBeVisible();
    await expect(page.locator('[data-flashcard]')).toContainText('Corrected question?');
    expect(rated).toEqual([expect.objectContaining({ position: 0, item_id: 'unit_item:c1', rev: 1 })]);
  });

  test('a quiz question, while it runs and in the results; and one that was taken out meanwhile', async ({ page }) => {
    const sent = await takeReports(page);
    const answers: Record<number, number> = {};
    let removed = false;
    const question = (i: number) => ({
      item_id: `unit_item:q${i}`, rev: 0, question: `Quiz question ${i}?`, options: ['Right', 'Wrong'], bloom_level: 1, q_index: i,
      ...(i in answers ? { user_answer_index: answers[i], is_correct: answers[i] === 0, correct_index: 0, explanation: 'Because.' } : { user_answer_index: -1, is_correct: false }),
    });
    const questions = () => (removed ? [0, 2] : [0, 1, 2]).map(question);
    await page.route(path('quiz'), route => route.fulfill({ json: {
      status: 'ready', quiz_id: 'quiz_draft:d1', course_code: course(), topic: 'Junctions', adaptive: false, bloom_levels: [],
      answered: Object.keys(answers).length, total: questions().length, questions: questions(),
    } }));
    await page.route(apiPath('/quiz/answer'), route => {
      const { q_index, answer_index } = route.request().postDataJSON();
      if (q_index === 1) {
        removed = true;
        return route.fulfill({ status: 409, json: { detail: 'Your faculty has just changed this question.' } });
      }
      answers[q_index] = answer_index;
      return route.fulfill({ json: { q_index, user_answer_index: answer_index, is_correct: answer_index === 0, correct_index: 0, explanation: 'Because.', source: null } });
    });
    await page.route(apiPath('/quiz/save'), route => route.fulfill({ json: { id: 'quiz:q1', status: 'saved', score: 1, total: 2, questions: questions(), rewards: null, step_reward: null } }));

    await page.goto(`/student/quiz?course=${course()}&unit=${encodeURIComponent(UNIT)}`);
    await expect(page.getByRole('heading', { name: 'Quiz question 0?' })).toBeVisible({ timeout: 15000 });
    await page.getByRole('button', { name: 'Report this question' }).click();
    const slip = page.getByRole('dialog', { name: 'What’s wrong with this question?' });
    await slip.getByRole('radio', { name: 'More than one answer is right' }).check();
    // Letters are the answers of the quiz, but not in here.
    await slip.getByRole('textbox').fill('a and b');
    await slip.getByRole('textbox').press('a');
    await slip.getByRole('button', { name: 'Send report' }).click();
    await expect(page.getByRole('button', { name: 'Reported' })).toBeVisible();
    expect(sent).toEqual([{ item: 'unit_item:q0', body: { reason: 'ambiguous', note: 'a and ba' } }]);
    expect(answers).toEqual({});

    await page.getByRole('button', { name: /Right/ }).click();
    await page.getByRole('button', { name: 'Next question' }).click();
    await expect(page.getByRole('heading', { name: 'Quiz question 1?' })).toBeVisible();
    await page.getByRole('button', { name: /Right/ }).click();
    await expect(page.getByRole('heading', { name: 'Quiz question 2?' })).toBeVisible();
    await page.getByRole('button', { name: /Wrong/ }).click();
    await page.getByRole('button', { name: 'See results' }).click();
    await expect(page.getByRole('heading', { name: '1 of 2 correct' })).toBeVisible();
    await expect(page.getByText('Quiz question 1?')).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Reported: Quiz question 0?' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Report this question: Quiz question 2?' })).toBeVisible();
    await shots(page, 'quiz-results-report');
  });
});
