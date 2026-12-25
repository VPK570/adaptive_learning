import { test, expect, type Page } from '@playwright/test';
import { apiPath, loadRun, shots } from './support';

const UNIT = 'unit:u1';
const course = () => loadRun().courses[0].code;
const path = (rest: string) => apiPath(`/courses/${course()}/units/unit%3Au1/${rest}`);
const card = (n: number) => ({ item_id: `unit_item:c${n}`, rev: 0, question: `Question ${n}?`, answer: `Answer ${n}`, from_unit: null, source: null });

/** Two cards in round 1 and one new one in round 2, answered as the server would. */
async function setUpCards(page: Page) {
  let laps = [{ round: 1, redo: false, cards: [1, 2], results: [] as boolean[] }];
  const wrong = (lap: (typeof laps)[0]) => lap.cards.filter((_, i) => lap.results[i] === false);
  const state = () => {
    const lap = laps.at(-1)!;
    const over = lap.results.length === lap.cards.length;
    const second = laps.some(l => l.round === 2);
    return {
      status: 'ready', unit: { id: UNIT, title: 'Junctions' }, lap: laps.length - 1, round: lap.round, redo: lap.redo,
      cards: lap.cards.map(card), results: lap.results, wrong: over ? wrong(lap).length : 0,
      round_2: over && !second ? { wrong: wrong(laps[0]).length, new: 1 } : null, finished: over && second,
      scoreboard: over && second ? { ms: 5000, cards: [1, 2, 3].map(n => ({ ...card(n), topic: 'Junctions', rounds: [n === 3 ? null : n > 1, n === 2 ? null : true], result: n === 1 ? 'corrected' : 'right', redone: false })) } : null,
    };
  };
  const latencies: number[] = [];
  await page.route(path('flashcards'), route => route.fulfill({ json: state() }));
  await page.route(path('flashcards/rate'), route => {
    const { lap, position, known, latency_ms } = route.request().postDataJSON();
    expect([lap, position]).toEqual([laps.length - 1, laps.at(-1)!.results.length]);
    latencies.push(latency_ms);
    laps.at(-1)!.results.push(known);
    const step_reward = state().finished ? { step: 'flashcards', xp_awarded: 5, xp_total: 60, level: 1, streak_days: 4, new_badges: [], duplicate: false, capped: false } : null;
    return route.fulfill({ json: { ...state(), step_reward, rewards: step_reward && { ...step_reward, xp_awarded: 6 } } });
  });
  await page.route(path('flashcards/next'), route => {
    const { redo } = route.request().postDataJSON();
    laps = [...laps, redo
      ? { round: laps.at(-1)!.round, redo, cards: wrong(laps.at(-1)!), results: [] }
      : { round: 2, redo, cards: [...wrong(laps[0]), 3], results: [] }];
    return route.fulfill({ json: state() });
  });
  await page.goto(`/student/courses/${course()}/flashcards?unit=${encodeURIComponent(UNIT)}&exam=CAT1`);
  return { latencies };
}

test.describe('Practice of a unit', () => {
  test('two rounds of flashcards, a redo in between, and leaving halfway', async ({ page }) => {
    const { latencies } = await setUpCards(page);
    const flashcard = page.locator('[data-flashcard]');
    await expect(page.getByText('Round 1. Card 1 of 2')).toBeVisible({ timeout: 15000 });
    await expect(page.getByRole('button', { name: 'Got it' })).toHaveCount(0);
    // With the keyboard only.
    await expect(flashcard).toBeFocused();
    await page.keyboard.press('Space');
    await page.keyboard.press('ArrowLeft');
    await expect(page.getByText('Round 1. Card 2 of 2')).toBeVisible();
    await expect(flashcard).toHaveAttribute('aria-pressed', 'false');

    await page.reload();
    await expect(page.getByText('Round 1. Card 2 of 2')).toBeVisible({ timeout: 15000 });
    await page.getByRole('button', { name: 'Show answer' }).click();
    await page.getByRole('button', { name: 'Got it' }).click();
    await expect(page.getByRole('heading', { name: 'You knew 1 of 2' })).toBeFocused();
    await expect(page.getByText('Round 2 has the 1 card you got wrong in round 1 and 1 new one.')).toBeVisible();

    await page.getByRole('button', { name: 'Redo the 1 card you got wrong' }).click();
    await expect(page.getByText('Round 1, wrong cards again. Card 1 of 1')).toBeVisible();
    await expect(flashcard).toContainText('Question 1?');
    await page.keyboard.press('Space');
    await page.keyboard.press('ArrowRight');
    await page.getByRole('button', { name: 'Start round 2' }).click();
    for (const n of [1, 2]) {
      await expect(page.getByText(`Round 2. Card ${n} of 2`)).toBeVisible();
      await page.keyboard.press('Space');
      await page.keyboard.press('ArrowRight');
    }
    await expect(page.getByRole('link', { name: 'Take the quiz' })).toHaveAttribute('href', /\/student\/quiz\?course=.+&unit=unit%3Au1&exam=CAT1$/);
    // Finishing pays once: not when the page is opened again.
    await expect(page.getByText('5 XP for finishing the flashcards')).toBeVisible();
    await expect(page.getByText('4 days in a row')).toBeVisible();
    await shots(page, 'step-reward-flashcards');
    await page.reload();
    await expect(page.getByRole('link', { name: 'Take the quiz' })).toBeVisible();
    await expect(page.getByText('5 XP for finishing the flashcards')).toHaveCount(0);
    expect(latencies).toHaveLength(5);
    expect(latencies.every(ms => ms >= 0 && ms < 60_000)).toBe(true);
  });

  test('cards that are still being made', async ({ page }) => {
    let status = 'making';
    await page.route(path('flashcards'), route => route.fulfill({ json: { status, unit: { id: UNIT, title: 'Junctions' } } }));
    await page.goto(`/student/courses/${course()}/flashcards?unit=${encodeURIComponent(UNIT)}`);
    await expect(page.getByText('The flashcards are being made')).toBeVisible({ timeout: 15000 });
    status = 'failed';
    await expect(page.getByText('The flashcards aren’t ready')).toBeVisible({ timeout: 15000 });
  });

  test('the quiz of a unit, picked up where it was left, goes back to the roadmap', async ({ page }) => {
    const levels = [1, 3, 5];
    let answered = 1;
    const question = (i: number) => ({
      question: `Quiz question ${i + 1}?`, options: ['Right', 'Wrong'], bloom_level: levels[i], q_index: i,
      ...(i < answered ? { user_answer_index: 0, is_correct: true, correct_index: 0, explanation: 'Because.' } : { user_answer_index: -1, is_correct: false }),
    });
    await page.route(path('quiz'), route => route.fulfill({ json: {
      status: 'ready', quiz_id: 'quiz_draft:d1', course_code: course(), topic: 'Junctions', adaptive: false, bloom_levels: [],
      answered, total: 3, questions: levels.map((_, i) => question(i)),
    } }));
    await page.route(apiPath('/quiz/answer'), route => {
      const { q_index, answer_index } = route.request().postDataJSON();
      answered = q_index + 1;
      return route.fulfill({ json: { q_index, user_answer_index: answer_index, is_correct: answer_index === 0, correct_index: 0, explanation: 'Because.', source: null } });
    });
    await page.route(apiPath('/quiz/save'), route => route.fulfill({ json: {
      id: 'quiz:q1', status: 'saved', score: 2, total: 3, questions: route.request().postDataJSON().questions, rewards: null,
      step_reward: { step: 'quiz', xp_awarded: 0, xp_total: 200, level: 2, streak_days: 1, new_badges: [], duplicate: false, capped: true } } }));

    await page.goto(`/student/quiz?course=${course()}&unit=${encodeURIComponent(UNIT)}&exam=CAT1`);
    await expect(page.getByRole('heading', { name: 'Quiz question 2?' })).toBeVisible({ timeout: 15000 });
    await expect(page.getByText('Medium', { exact: true })).toBeVisible();
    await page.keyboard.press('a');
    await page.getByRole('button', { name: 'Next question' }).click();
    await expect(page.getByText('Hard', { exact: true })).toBeVisible();
    await page.keyboard.press('b');
    await page.getByRole('button', { name: 'See results' }).click();
    await expect(page.getByRole('heading', { name: '2 of 3 correct' })).toBeVisible();
    await expect(page.getByText('You’ve finished the quiz')).toBeVisible();
    await expect(page.getByText('That’s all the XP for today in this course')).toBeVisible();
    await shots(page, 'step-reward-quiz-capped');
    await expect(page.getByLabel('Score by kind of question')).toContainText('Easy');
    await expect(page.getByRole('button', { name: 'New quiz' })).toHaveCount(0);
    await expect(page.locator('main').getByRole('link', { name: 'Back to the roadmap' }).last()).toHaveAttribute('href', /\/roadmap\?exam=CAT1&unit=unit%3Au1$/);
  });
});
