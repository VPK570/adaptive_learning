import { test, expect, type Page } from '@playwright/test';
import type { SubjectGoal } from '../src/lib/api/types';
import { ringArcs, studyTimes } from '../src/lib/studyTimes';
import { apiPath, loadRun, shots } from './support';

test.describe('Student Dashboard', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/student/dashboard');
  });

  test('page loads with greeting and sidebar', async ({ page }) => {
    await expect(page.getByText(/welcome back/i)).toBeVisible({ timeout: 10000 });
    await expect(page.getByText('Vbook LM')).toBeVisible();
    const nav = page.getByRole('navigation', { name: 'Primary' });
    for (const name of ['Home', 'Quiz', 'Flashcards', 'Revision', 'Progress', 'Rewards']) {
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

/** Subjects with their goals, as GET /courses and GET /students/me/goals send them. */
async function subjects(page: Page, goals: (SubjectGoal['goal'])[]) {
  const list = goals.map((goal, i) => ({
    course_code: `S${i + 1}`, course_name: ['Electronic devices', 'Physics', 'Engineering mathematics', 'Data structures', 'Chemistry', 'English', 'Economics', 'Machine drawing'][i],
    icon: ['circuit', 'atom', 'sigma', 'code', 'flask', 'languages', 'coins', 'cog'][i], owner_name: i === 1 ? null : `Dr. Rao ${i}`, goal,
  }));
  await page.route(apiPath('/courses'), route => route.fulfill({ json: list.map(({ goal: _goal, ...c }) => ({ ...c, description: '' })) }));
  await page.route(apiPath('/students/me/goals'), route => route.fulfill({ json: { subjects: list } }));
  return list;
}
const goal = (over: Partial<NonNullable<SubjectGoal['goal']>>) => ({ module_no: 2, title: 'Diodes', percent: 60, state: 'units' as const, next_unit: 'Rectifiers', modules: 4, modules_done: 1, ...over });

test.describe('Subject boxes', () => {
  test('a box has the progress of the current module and opens the roadmap', async ({ page }) => {
    let requests = 0;
    page.on('request', r => { if (new URL(r.url()).pathname === '/students/me/goals') requests += 1; });
    await subjects(page, [goal({}), null, goal({ module_no: 1, title: 'Matrices', percent: 100, state: 'test', next_unit: null }),
      goal({ percent: 100, state: 'done', next_unit: null }), goal({ module_no: 0, title: 'Topics', percent: 100, state: 'waiting', next_unit: null })]);
    await page.goto('/student/dashboard');
    const list = page.getByRole('region', { name: 'Your courses' });
    const box = list.getByRole('link', { name: /Electronic devices.*60% of Module 2: Diodes/ });
    await expect(box).toContainText('Taught by Dr. Rao 0', { timeout: 10000 });
    await expect(box).toContainText('Next: Rectifiers');
    // 60% done and nothing known yet: both are said, and neither is "not started".
    await expect(box).toContainText('0% known so far');
    await expect(list.getByText('Not started')).toHaveCount(1); // Physics, without a roadmap
    await expect(list.getByRole('link', { name: /Engineering mathematics.*100%/ })).toContainText('The module test is next.');
    await expect(list.getByRole('link', { name: /Data structures.*100%/ })).toContainText('All 4 modules finished');
    await expect(list.getByRole('link', { name: /Chemistry.*100%/ })).toContainText('isn’t published yet');
    const plain = list.getByRole('link', { name: /Physics/ });
    await expect(plain).toHaveCount(1);
    await expect(plain).toContainText('No faculty yet');
    await expect(plain).toHaveAttribute('href', '/student/courses/S2');
    await expect(list.getByRole('link', { name: 'Notes and tutor for Electronic devices' })).toHaveAttribute('href', '/student/courses/S1');
    expect(requests).toBe(1);
    await shots(page, 'home-subjects');
    await page.setViewportSize({ width: 360, height: 780 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(0);
    await box.click();
    await expect(page).toHaveURL('/student/courses/S1/roadmap');
  });

  test('one subject, and courses still open when the progress can’t be loaded', async ({ page }) => {
    await subjects(page, [goal({ percent: 0, modules_done: 0 })]);
    await page.goto('/student/dashboard');
    const list = page.getByRole('region', { name: 'Your courses' });
    await expect(list.getByRole('link', { name: /0% of Module 2/ })).toBeVisible({ timeout: 10000 });
    await expect(list.getByText('Not started')).toHaveCount(1);
    await shots(page, 'home-one');
    await page.route(apiPath('/students/me/goals'), route => route.fulfill({ status: 500, json: { detail: 'Internal server error' } }));
    await page.reload();
    await expect(list.getByRole('alert')).toContainText('Couldn’t load how far your roadmaps are.', { timeout: 20000 });
    await expect(list.getByRole('link', { name: /Electronic devices/ })).toHaveAttribute('href', '/student/courses/S1');
  });
});

test.describe('Study time', () => {
  /** Minutes in the words of the page. */
  const minutes = (text: string) => {
    const [, h, m] = /(?:(\d+) h)?\s*(?:(\d+) min)?/.exec(text.replace('under 1 min', ''))!;
    return Number(h ?? 0) * 60 + Number(m ?? 0);
  };

  test('times always add up to the total', () => {
    expect(studyTimes([65, 5])).toEqual({ total: '1 min 10 s', parts: ['1 min 05 s', '5 s'] });
    expect(studyTimes([7200])).toEqual({ total: '2 h', parts: ['2 h'] });
    expect(studyTimes([100_000, 20]).parts[1]).toBe('under 1 min');
    for (const parts of [[1859, 1859, 59, 59, 59], [40_000, 30, 30, 1], [3659, 59, 59], [90, 3600, 45, 45]]) {
      const words = studyTimes(parts);
      expect(words.parts.map(minutes).reduce((a, b) => a + b, 0)).toBe(minutes(words.total));
    }
  });

  test('every part of the ring can be seen, and together they are the whole ring', () => {
    for (const parts of [[100], [50, 50], [100_000, 1, 1, 1], [9, 8, 7, 6, 5, 4, 3, 2, 1]]) {
      const { arcs } = ringArcs(parts);
      expect(arcs.length).toBeLessThanOrEqual(6);
      expect(arcs[0].from).toBe(0);
      expect(arcs.at(-1)!.to).toBeCloseTo(1);
      for (const a of arcs) expect(a.to - a.from).toBeGreaterThanOrEqual(0.0499);
    }
    expect(ringArcs([]).arcs).toEqual([]);
    expect(ringArcs([3, 1]).arcs[0].to).toBeCloseTo(0.75); // true to size when all are big enough
  });

  const time = (page: Page, seconds: number[]) => page.route(apiPath('/students/me/study-time'), route => route.fulfill({ json: {
    since: '2026-11-03', courses: seconds.map((s, i) => ({ course_code: `S${i + 1}`, seconds: s, activities: {},
      course_name: ['Electronic devices', 'Physics', 'Engineering mathematics', 'Data structures', 'Chemistry', 'English', 'Economics', 'Machine drawing'][i] })) } }));

  test('the list has every subject with its time, and the total', async ({ page }) => {
    await subjects(page, [goal({}), goal({}), null, null, null, null, null, null]);
    await time(page, [18_000, 9_000, 7_230, 3_600, 1_800, 900, 600, 20]);
    await page.goto('/student/dashboard');
    const region = page.getByRole('region', { name: 'Study time' });
    await expect(region.getByRole('listitem')).toHaveCount(8, { timeout: 10000 });
    await expect(region.getByRole('listitem').first()).toContainText('Electronic devices5 h');
    await expect(region.getByRole('listitem').last()).toContainText('under 1 min');
    const shown = await region.getByRole('listitem').locator('span:last-child').allInnerTexts();
    const total = (await region.getByText(/^Total/).locator('..').innerText()).replace(/^Total\s*/, '');
    expect(shown.map(minutes).reduce((a, b) => a + b, 0)).toBe(minutes(total));
    await expect(region.getByText(/Counted since (3 Nov|Nov 3)/)).toBeVisible();
    await expect(region.locator('svg text')).toHaveText(['1', '2', '3', '4', '5', '6+']); // numbered, not only coloured
    await shots(page, 'home-time-many');
  });

  test('a few subjects, one with very little time', async ({ page }) => {
    await subjects(page, [goal({}), goal({ percent: 20 }), null]);
    await time(page, [18_000, 9_000, 60]);
    await page.goto('/student/dashboard');
    const region = page.getByRole('region', { name: 'Study time' });
    await expect(region.getByText(/drawn a little wider/)).toBeVisible({ timeout: 10000 });
    await region.getByRole('listitem').nth(1).hover();
    await expect(region.locator('p[aria-hidden]')).toContainText('2 h 30 min');
    await page.mouse.move(0, 0);
    await shots(page, 'home-time-few');
    await time(page, [1505]);
    await page.reload();
    await expect(region.getByRole('listitem')).toHaveText(/Electronic devices25 min 05 s/);
    await shots(page, 'home-time-one');
  });

  test('without study time it says how to get some', async ({ page }) => {
    await time(page, []);
    await page.goto('/student/dashboard');
    await expect(page.getByRole('region', { name: 'Study time' })).toContainText('the minutes add up here for each subject', { timeout: 10000 });
  });
});
