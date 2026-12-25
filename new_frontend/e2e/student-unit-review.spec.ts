import { test, expect, type Page } from '@playwright/test';
import { locateQuote } from '../src/app/student/courses/[code]/read/findQuote';
import { apiPath, loadRun, makePdf } from './support';

const UNIT = 'unit:u1';
const SHOTS = process.env.E2E_SHOTS;
const course = () => loadRun().courses[0].code;
const unitPath = (rest: string) => apiPath(`/courses/${course()}/units/unit%3Au1/${rest}`);
const QUOTE = 'conducts current in one direction only';
// The quote is over two lines, page 3 is a scan, page 4 says something else.
const notes = makePdf([
  ['An introduction.'],
  ['Some text comes first.', 'A diode con-', 'ducts current in  one', 'direction only, says the book.', 'More text.'],
  [],
  ['This page was rewritten.'],
]);
const source = (page: number, quote?: string) => ({ document_id: 'document:n', document: 'Notes.pdf', page, ...(quote && { quote }) });

/** For looking at the screens by hand: E2E_SHOTS=folder. */
async function shots(page: Page, name: string) {
  if (!SHOTS) return;
  for (const theme of ['light', 'dark']) {
    await page.evaluate(dark => document.documentElement.classList.toggle('dark', dark), theme === 'dark');
    for (const width of [360, 1280]) {
      await page.setViewportSize({ width, height: 900 });
      await page.waitForTimeout(400);
      await page.screenshot({ path: `${SHOTS}/${name}-${width}-${theme}.png`, fullPage: true });
    }
  }
  await page.evaluate(() => document.documentElement.classList.remove('dark'));
}

async function serveNotes(page: Page) {
  const code = course();
  await page.route(apiPath(`/courses/${code}`), async route => {
    const res = await route.fetch();
    await route.fulfill({ json: { ...await res.json(), documents: [{ name: 'Notes.pdf', file_url: `/pdfs/${code}/notes.pdf` }] } });
  });
  await page.route(apiPath(`/pdfs/${code}/notes.pdf`), route => route.fulfill({ body: notes, contentType: 'application/pdf' }));
}

const overflow = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - innerWidth);

type Result = 'right' | 'corrected' | 'wrong';
const LONG = 'What does a diode do with a current that tries to flow against its direction, below the breakdown voltage?';

/** 14 cards of the unit and 3 old ones, after both rounds. */
function finishedCards() {
  const scored = (i: number, result: Result, rounds: (boolean | null)[], extra = {}) => ({
    question: i === 2 ? LONG : `Question ${i}?`, answer: `Answer ${i} says what it is.`, topic: i % 2 ? 'Junctions' : 'Rectifiers',
    from_unit: null, source: source(2, QUOTE), rounds, result, redone: false, ...extra,
  });
  const own = Array.from({ length: 14 }, (_, i) => (
    i === 2 ? scored(i, 'wrong', [false, false], { redone: true })
      : i === 4 || i === 7 ? scored(i, 'corrected', [false, true])
        : i === 11 ? scored(i, 'wrong', [null, false], { source: null })
          : scored(i, 'right', i < 8 ? [true, null] : [null, true])));
  const old = (['right', 'corrected', 'wrong'] as const).map((result, i) => scored(20 + i, result,
    [[true, null], [false, true], [false, false]][i], { from_unit: 'Semiconductors', source: source(4, 'words that are gone') }));
  return { cards: [...own, ...old], ms: 250_000 };
}

test.use({ actionTimeout: 30_000 });

test.describe('Going over a unit', () => {
  test('quotes are found whatever the PDF did to them', () => {
    const at = (texts: string[], quote: string) => {
      const found = locateQuote(texts, quote);
      return found && texts.map((t, i) => t.slice(i === found[0][0] ? found[0][1] : 0, i === found[1][0] ? found[1][1] + 1 : undefined))
        .slice(found[0][0], found[1][0] + 1).join('|');
    };
    expect(at(['A diode con-', 'ducts  current', ' in one'], 'conducts current in')).toBe('con-|ducts  current| in');
    expect(at(['The ﬁrst “naïve” e\u0301tude'], 'first "naive" étude')).toBe('ﬁrst “naïve” e\u0301tude');
    expect(at(['Sp aced o ut words'], 'spaced out words')).toBe('Sp aced o ut words');
    expect(at(['a table top; be able to'], 'able to')).toBe('able to');
    expect(at(['a table top'], 'able to')).toBeNull();
    // Goes on over the page.
    expect(at(['Current flows in one'], 'Current flows in one direction only')).toBe('Current flows in one');
    expect(at(['Current flows'], 'Current flows in one direction only')).toBeNull();
    expect(at([], 'Current flows')).toBeNull();
    expect(at(['x'], '--')).toBeNull();
  });

  test('the scoreboard, with a look at the notes and back to the same card', async ({ page }) => {
    await serveNotes(page);
    const scoreboard = finishedCards();
    let lap = { lap: 1, round: 2, redo: false, cards: [scoreboard.cards[2], scoreboard.cards[13]], results: [false] as boolean[], wrong: 0 };
    const state = () => {
      const finished = lap.redo || lap.results.length === 2;
      return { status: 'ready', unit: { id: UNIT, title: 'Junctions' }, round_2: null, ...lap,
        cards: lap.cards.map(({ question, answer, from_unit }) => ({ question, answer, from_unit, source: null })),
        finished, scoreboard: finished ? scoreboard : null };
    };
    await page.route(unitPath('flashcards'), route => route.fulfill({ json: state() }));
    await page.route(unitPath('flashcards/rate'), route => {
      lap = { ...lap, results: [...lap.results, route.request().postDataJSON().known], wrong: 2 };
      return route.fulfill({ json: { ...state(), rewards: null } });
    });
    await page.route(unitPath('flashcards/next'), route => {
      lap = { lap: 2, round: 2, redo: true, cards: [scoreboard.cards[2], scoreboard.cards[16]], results: [], wrong: 0 };
      return route.fulfill({ json: state() });
    });
    const url = `/student/courses/${course()}/flashcards?unit=${encodeURIComponent(UNIT)}&exam=CAT1`;
    await page.goto(url);
    await page.getByRole('button', { name: 'Show answer' }).click();
    await page.getByRole('button', { name: 'Got it' }).click();

    // Old cards aren't in the score of the unit.
    await expect(page.getByRole('heading', { name: 'You know 12 of 14' })).toBeFocused();
    await expect(page.getByText('Junctions, after both rounds, in 4 min 10 s.')).toBeVisible();
    const own = page.getByRole('region', { name: 'This unit’s cards' });
    await expect(own).toContainText('Round 1: 5 of 8 known');
    await expect(own).toContainText('Round 2: 7 of 9 known');
    await expect(own.getByRole('listitem')).toHaveText(['10 right', '2 corrected in round 2', '2 still wrong']);
    const old = page.getByRole('region', { name: 'Old mistakes, asked again' });
    await expect(old).toContainText('From Semiconductors.');
    await expect(old.getByRole('listitem').filter({ hasText: /right|corrected|still wrong$/ }).first()).toHaveText('1 right');
    await expect(page.getByRole('region', { name: 'Topics that need work' }).getByRole('listitem')).toHaveCount(2);
    const missed = page.getByRole('region', { name: 'Still learning' });
    await expect(missed.getByRole('listitem')).toHaveCount(2);
    await expect(missed.getByText('You got it when you went over it again.')).toHaveCount(1);
    // One of them has no source.
    await expect(missed.getByRole('link', { name: /^Go to PDF/ })).toHaveCount(1);
    await expect(page.getByRole('link', { name: 'Take the quiz' })).toBeVisible();
    await page.waitForTimeout(SHOTS ? 3000 : 0);
    await shots(page, 'scoreboard');
    await page.setViewportSize({ width: 360, height: 740 });
    expect(await overflow(page)).toBeLessThanOrEqual(0);

    const link = missed.getByRole('link', { name: `Go to PDF, page 2 for: ${LONG}` });
    await link.click();
    await expect(page.getByText('The marked lines explain this answer.')).toBeVisible({ timeout: 20000 });
    await expect(page.locator('[data-quote] span')).toHaveCount(3);
    await expect(page.locator('[data-quote] span').first()).toBeInViewport();
    const box = (await page.locator('[data-quote] span').nth(1).boundingBox())!;
    const line = (await page.getByText('ducts current in one', { exact: true }).boundingBox())!;
    expect(Math.abs(box.y - line.y)).toBeLessThan(8);
    await shots(page, 'notes-found');
    // Straight after scrolling, while the reader is about to put the new page in the URL.
    await page.getByRole('button', { name: 'Next page' }).click();
    await page.getByRole('link', { name: 'Go back' }).last().click();
    await expect(link).toBeFocused({ timeout: 20000 });
    await expect(link).toBeInViewport();

    // With the browser's own button as well.
    await old.getByRole('link', { name: /^Go to PDF/ }).click();
    await expect(page.getByText('We couldn’t find the exact lines, but the answer comes from this page.')).toBeVisible({ timeout: 20000 });
    await expect(page.getByText('This page was rewritten.')).toBeInViewport();
    await page.goBack();
    await expect(old.getByRole('link', { name: /^Go to PDF/ })).toBeFocused({ timeout: 20000 });

    // Opened again halfway through going over the wrong ones, it is still the scoreboard.
    await page.getByRole('button', { name: 'Redo the 2 cards you got wrong' }).click();
    await expect(page.getByText('Round 2, wrong cards again. Card 1 of 2')).toBeVisible();
    await page.reload();
    await expect(page.getByRole('heading', { name: 'You know 12 of 14' })).toBeVisible({ timeout: 20000 });
    await page.getByRole('button', { name: 'Go on with your wrong cards' }).click();
    await expect(page.getByText('Round 2, wrong cards again. Card 1 of 2')).toBeVisible();
    await page.getByRole('button', { name: 'Show answer' }).click();
    await page.getByRole('button', { name: 'Got it' }).click();
    await expect(page.getByText('An old mistake, from “Semiconductors”').first()).toBeVisible();
    await shots(page, 'old-card');
  });

  test('a scan and a page without a quote say so', async ({ page }) => {
    await serveNotes(page);
    const read = `/student/courses/${course()}/read?doc=Notes.pdf`;
    await page.goto(`${read}&page=3&mark=3&quote=anything+at+all&back=${encodeURIComponent('/student/dashboard')}`);
    await expect(page.getByText('This page is a scan, so we can’t mark the lines.')).toBeVisible({ timeout: 20000 });
    await shots(page, 'notes-scan');
    await expect(page.getByRole('link', { name: 'Go back' }).last()).toHaveAttribute('href', '/student/dashboard');
    await page.goto(`${read}&page=4&mark=4`);
    await expect(page.getByText('The answer comes from this page.')).toBeVisible({ timeout: 20000 });
    await page.goto(`${read}&page=40&mark=40&quote=anything&back=${encodeURIComponent('https://example.com/student/')}`);
    await expect(page.getByText('Page 40 isn’t in these notes any more, so they open at the start.')).toBeVisible({ timeout: 20000 });
    await expect(page.getByRole('link', { name: 'Go back' })).toHaveCount(0);
  });

  test('from quiz results to the notes and back', async ({ page }) => {
    await serveNotes(page);
    const item = (i: number) => ({ question: `Result ${i}?`, options: ['Right', 'Wrong'], bloom_level: 1, correct_index: 0,
      user_answer_index: i ? 1 : 0, is_correct: !i, explanation: 'Because.', latency_ms: 5000, source: i === 2 ? null : source(2, QUOTE) });
    const questions = Array.from({ length: 12 }, (_, i) => item(i));
    await page.route(apiPath('/quiz/saved/quiz%3Aq1/result'), route => route.fulfill({ json: {
      id: 'quiz:q1', score: 1, total: 12, questions, skip: null, course_code: course(), topic: 'Junctions', bloom_levels: [], avg_latency_ms: 5000 } }));
    let started = 0;
    await page.route(unitPath('quiz'), route => { started++; return route.abort(); });
    await page.goto(`/student/quiz?course=${course()}&unit=${encodeURIComponent(UNIT)}&result=quiz%3Aq1`);
    await expect(page.getByRole('heading', { name: '1 of 12 correct' })).toBeVisible({ timeout: 20000 });
    await expect(page.getByText('Junctions, in 1 min 00 s')).toBeVisible();
    await expect(page.getByRole('link', { name: /^Go to PDF/ })).toHaveCount(10);         // not for a right one or one without a source
    const link = page.getByRole('link', { name: 'Go to PDF, page 2 for: Result 9?' });
    await link.click();
    await expect(page.getByText('The marked lines explain this answer.')).toBeVisible({ timeout: 20000 });
    await page.getByRole('link', { name: 'Go back' }).last().click();
    await expect(link).toBeFocused({ timeout: 20000 });
    await expect(link).toBeInViewport();
    expect(started).toBe(0);
  });
});

test.describe('I already know this', () => {
  /** One unit whose skip quiz has five questions; the first option is right. */
  async function setUp(page: Page) {
    let skip: 'open' | 'started' | null = 'open';
    let outcome: { passed: boolean } | null = null;
    const steps = () => (outcome?.passed ? { read: 'skipped', flashcards: 'skipped', quiz: 'done' } : { read: 'open', flashcards: 'locked', quiz: 'locked' });
    await page.route(apiPath(`/courses/${course()}/roadmap`), route => route.fulfill({ json: {
      exams: [{ name: 'CAT1', modules: [1], confirmed: true }, { name: 'CAT2', modules: [], confirmed: false }, { name: 'FAT', modules: [], confirmed: false }],
      modules: [{ module_no: 1, title: 'Diodes', percent: outcome?.passed ? 50 : 0, units: [
        { id: UNIT, title: 'Junctions', topics: ['Junctions'], steps: steps(), skipped: !!outcome?.passed, skip },
        { id: 'unit:u2', title: 'Rectifiers', topics: ['Rectifiers'], skipped: false, skip: outcome?.passed ? 'open' : null,
          steps: { read: outcome?.passed ? 'open' : 'locked', flashcards: 'locked', quiz: 'locked' } },
      ] }],
    } }));
    const questions = Array.from({ length: 5 }, (_, i) => ({ question: `Skip question ${i + 1}?`, options: ['Right', 'Wrong'], bloom_level: i + 1, q_index: i,
      user_answer_index: -1, is_correct: false }));
    await page.route(unitPath('skip'), route => {
      skip = 'started';
      return route.fulfill({ json: { status: 'ready', quiz_id: 'quiz_draft:s1', course_code: course(), topic: 'Junctions', adaptive: false, skip: true,
        bloom_levels: [], answered: 0, total: 5, questions } });
    });
    await page.route(apiPath('/quiz/answer'), route => {
      const { q_index, answer_index } = route.request().postDataJSON();
      return route.fulfill({ json: { q_index, user_answer_index: answer_index, is_correct: answer_index === 0, correct_index: 0, explanation: 'Because.', source: source(2, QUOTE) } });
    });
    let saved: object = {};
    await page.route(apiPath('/quiz/saved/quiz%3As1/result'), route => route.fulfill({ json: { ...saved, course_code: course(), topic: 'Junctions', bloom_levels: [] } }));
    await page.route(apiPath('/quiz/save'), route => {
      const sent = route.request().postDataJSON().questions.map((q: object) => ({ ...q, source: source(2, QUOTE) }));
      const score = sent.filter((q: { is_correct: boolean }) => q.is_correct).length;
      outcome = { passed: score >= 3 };
      skip = null;
      saved = { id: 'quiz:s1', score, total: 5, questions: sent, skip: { passed: score >= 3, needed: 3 } };
      return route.fulfill({ json: { ...saved, status: 'saved', rewards: null } });
    });
    await page.goto(`/student/courses/${course()}/roadmap?exam=CAT1`);
  }
  const answer = async (page: Page, keys: string) => {
    for (const [i, key] of [...keys].entries()) {
      await expect(page.getByRole('heading', { name: `Skip question ${i + 1}?` })).toBeVisible();
      await page.keyboard.press(key);
      await page.getByRole('button', { name: i === keys.length - 1 ? 'See results' : 'Next question' }).click();
    }
  };

  test('passing stamps the unit as skipped', async ({ page }) => {
    await setUp(page);
    const first = page.getByRole('listitem').filter({ has: page.getByRole('heading', { level: 3, name: 'Junctions' }) });
    await expect(page.getByRole('link', { name: /^I already know this/ })).toHaveCount(1, { timeout: 20000 });
    await shots(page, 'roadmap-offer');
    await first.getByRole('link', { name: 'I already know this: Junctions' }).click();
    await expect(page.getByRole('heading', { name: 'Already know this unit?' })).toBeVisible({ timeout: 20000 });
    await expect(page.getByText('You have one try.')).toBeVisible();
    await shots(page, 'skip-offer');
    await page.getByRole('button', { name: 'Start the quiz' }).click();
    await answer(page, 'aabab');
    await expect(page.getByRole('heading', { name: 'You know this unit' })).toBeFocused();
    await expect(page.getByText('3 of 5 right, 3 needed')).toBeVisible();
    await expect(page.getByText('Read the pages, skipped')).toBeVisible();
    await expect(page.getByRole('link', { name: /^Go to PDF/ })).toHaveCount(2);
    await expect(page.getByRole('button', { name: 'Retake this quiz' })).toHaveCount(0);
    await page.waitForTimeout(1500);
    await shots(page, 'skip-passed');
    await page.locator('main').getByRole('link', { name: 'Back to the roadmap' }).last().click();
    await expect(first.getByText('Skipped: you already knew this')).toBeVisible({ timeout: 20000 });
    await expect(first.getByRole('link', { name: 'Read, skipped' })).toBeVisible();
    await shots(page, 'roadmap-skipped');
    // The results come back from the URL, without a second quiz; the offer doesn't.
    await page.goBack();
    await expect(page.getByRole('heading', { name: 'You know this unit' })).toBeVisible({ timeout: 20000 });
    await page.goto(`/student/quiz?course=${course()}&unit=${encodeURIComponent(UNIT)}&skip=1`);
    await expect(page.getByText('You’ve skipped this unit')).toBeVisible({ timeout: 20000 });
    await expect(page.getByRole('button', { name: 'Start the quiz' })).toHaveCount(0);
  });

  test('failing leads into the normal path', async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 740 });
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await setUp(page);
    await page.getByRole('link', { name: /^I already know this/ }).click();
    await page.getByRole('button', { name: 'Start the quiz' }).click();
    // Left open, it can be finished: that is still the same try.
    await expect(page.getByRole('heading', { name: 'Skip question 1?' })).toBeVisible();
    await page.goto(`/student/courses/${course()}/roadmap?exam=CAT1`);
    await page.getByRole('link', { name: 'Finish the quiz to skip: Junctions' }).click();
    await page.getByRole('button', { name: 'Go on with the quiz' }).click();
    await answer(page, 'aabbb');
    await expect(page.getByRole('heading', { name: 'This one needs a bit of study' })).toBeFocused();
    await expect(page.getByText('2 of 5 right, 3 needed')).toBeVisible();
    await expect(page.getByText('Read the pages, next')).toBeVisible();
    expect(await overflow(page)).toBeLessThanOrEqual(0);
    await expect(page.getByRole('link', { name: 'Start reading' })).toHaveAttribute('href', /\/read\?unit=unit%3Au1&exam=CAT1$/);
    await shots(page, 'skip-failed');
    await page.locator('main').getByRole('link', { name: 'Back to the roadmap' }).last().click();
    await expect(page.getByRole('link', { name: 'Read', exact: true })).toBeVisible({ timeout: 20000 });
    await expect(page.getByRole('link', { name: /already know this|Finish the quiz/ })).toHaveCount(0);
  });
});
