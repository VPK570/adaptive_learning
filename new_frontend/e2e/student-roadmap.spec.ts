import { test, expect, type Page } from '@playwright/test';
import type { Roadmap, RoadmapModule, RoadmapUnit, StudentTestState } from '../src/lib/api/types';
import { doodleFor } from '../src/lib/doodles';
import { nextUp, percentDone, unitState } from '../src/lib/roadmapNext';
import { road, roads } from '../src/lib/roadmapPath';
import { changes, remember } from '../src/lib/roadmapSeen';
import { apiPath, loadRun, makePdf, shots } from './support';

const notes = makePdf([['Diodes conduct one way.'], ['A second page.']]);

// ── A roadmap, as GET /courses/{code}/roadmap sends it ──

/** d(one), s(kipped), o(pen) or l(ocked) for read, flashcards and quiz. */
const unit = (id: string, title: string, states: string, over: Partial<RoadmapUnit> = {}): RoadmapUnit => {
  const [read, flashcards, quiz] = [...states].map(c => ({ d: 'done', s: 'skipped', o: 'open', l: 'locked' } as const)[c]!);
  return { id: `unit:${id}`, title, topics: [title], steps: { read, flashcards, quiz }, skipped: states.includes('s'), skip: null, last_at: null, ...over };
};
const testState = (over: Partial<StudentTestState> = {}): StudentTestState =>
  ({ state: 'locked', units_left: [], questions: 0, marks: 0, unmarked: 0, score: null, submitted_at: null, ...over });
const HANDED_IN = '2026-12-20T10:00:00Z';
const mod = (module_no: number, title: string, units: RoadmapUnit[], over: Partial<StudentTestState> = {}): RoadmapModule => ({
  module_no, title, units, percent: percentDone([{ module_no, title, percent: 0, units }]),
  test: units.length ? testState({ units_left: units.filter(u => Object.values(u.steps).some(s => s === 'open' || s === 'locked')).map(({ id, title: name }) => ({ id, title: name })), ...over }) : null,
});
const roadmap = (modules: RoadmapModule[], cat1 = [1]): Roadmap => ({
  modules, rewards: { xp_total: 1200, streak_days: 6, active_today: false },
  exams: [{ name: 'CAT1', modules: cat1, confirmed: true }, { name: 'CAT2', modules: [], confirmed: false }, { name: 'FAT', modules: [], confirmed: false }],
});

const code = () => loadRun().courses[0].code;
const url = (query = '') => `/student/courses/${code()}/roadmap${query}`;

/** Serves a roadmap that the test can change, and notes which animations start. */
async function serve(page: Page, first: Roadmap) {
  const server = { data: first };
  await page.route(apiPath(`/courses/${code()}/roadmap`), route => route.fulfill({ json: server.data }));
  await page.addInitScript(() => {
    const played: string[] = (window as any).played = [];
    document.addEventListener('animationstart', e => played.push(e.animationName.replace(/^.*_/, '')), true);
  });
  return server;
}
/** The movements of a moment that have started since the page was loaded. The pulse, and a card opening, are none. */
const played = async (page: Page) => (await page.evaluate(() => (window as any).played as string[])).filter(n => /^(draw|appear|land|opens|unlocks|stamp|burst|puff|stick)$/.test(n));
const named = (title: string) => new RegExp(`^(Unit \\d+: )?${title}(?![\\w-])`);
const stop = (page: Page, title: string) => page.getByRole('heading', { level: 3, name: named(title) }).getByRole('button');
const item = (page: Page, title: string) => page.getByRole('listitem').filter({ has: page.getByRole('heading', { level: 3, name: named(title) }) });
const goOn = (page: Page) => page.getByRole('link', { name: /^Continue/ });
const card = (page: Page) => page.getByRole('dialog');
const status = (page: Page) => page.locator('main').getByRole('status').first();
const wide = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
/** Long enough for everything a moment does to have started. */
const settle = (page: Page) => page.waitForTimeout(2600);

const FRESH = () => roadmap([
  mod(1, 'Diodes', [unit('u1', 'Junctions', 'oll', { skip: 'open' }), unit('u2', 'Rectifiers', 'lll')]),
  mod(2, 'Transistors', [unit('u3', 'BJT', 'oll')]),
]);
const HALF = () => roadmap([
  mod(1, 'Diodes', [unit('u1', 'Junctions', 'ddd'), unit('u2', 'Rectifiers', 'ddo', { last_at: '2026-12-20T09:00:00Z' }), unit('u3', 'Zener diodes', 'lll'), unit('u4', 'Clippers and clampers', 'lll')]),
  mod(2, 'Transistors', [unit('u5', 'BJT', 'oll')]),
], [1, 2]);

test.describe('Roadmap logic', () => {
  test('the percentage rounds as the server does, and an exam adds up its units', () => {
    // 3 of 24 is 12.5: Python makes that 12, and 9 of 24 (37.5) makes 38.
    const steps = (n: number, of: number) => Array.from({ length: of }, (_, i) => unit(`${i}`, `${i}`, [0, 1, 2].map(k => (i * 3 + k < n ? 'd' : 'l')).join('')));
    const of = (n: number, units: number) => percentDone([{ module_no: 1, title: '', percent: 0, units: steps(n, units) }]);
    expect([of(3, 8), of(9, 8), of(1, 1), of(2, 1), of(0, 2), of(6, 2)]).toEqual([12, 38, 33, 67, 0, 100]);
    expect(percentDone([])).toBe(0);
    // Not the average of the modules' percentages: 6 of 12 steps, though the modules have 100% and 33%.
    expect(percentDone([mod(1, 'a', [unit('a', 'a', 'ddd')]), mod(2, 'b', [unit('b', 'b', 'ddd'), unit('c', 'c', 'lll'), unit('d', 'd', 'lll')])])).toBe(50);
  });

  test('what to go on with is the same as on the home screen', () => {
    const name = (modules: RoadmapModule[], target?: string) => {
      const next = nextUp(modules, target);
      return next === null ? null : next.kind === 'step' ? `${next.step} ${next.unit.title}` : next.kind === 'done' ? 'done' : `${next.kind} ${next.module.module_no}`;
    };
    const a = mod(1, 'a', [unit('a', 'A', 'ddd', { last_at: '2026-01-01T10:00:00Z' })], { state: 'open' });
    const b = mod(2, 'b', [unit('b', 'B', 'oll')]);
    const c = mod(3, 'c', [unit('c', 'C', 'dol', { last_at: '2026-01-01T10:00:00.5Z' }), unit('d', 'D', 'lll')]);
    expect(name([a, b, c])).toBe('flashcards C');                 // the module worked in last
    expect(name([a, b])).toBe('test 1');
    expect(name([a, b, c], 'unit:b')).toBe('read B');             // the unit just worked on
    expect(name([a, b, c], 'unit:d')).toBe('flashcards C');       // it is locked: what opens it
    expect(name([a, b, c], 'unit:a')).toBe('test 1');             // it is finished: what comes after it
    const waiting = mod(1, 'a', [unit('a', 'A', 'ddd')], { state: 'making' });
    expect(name([waiting, b])).toBe('read B');
    expect(name([waiting])).toBe('waiting 1');
    const over = mod(1, 'a', [unit('a', 'A', 'dsd')], { state: 'marking', submitted_at: HANDED_IN });
    expect(name([over])).toBe('done');
    expect(name([mod(1, 'a', [unit('a', 'A', 'ddd'), unit('n', 'New', 'oll')], { state: 'ready', submitted_at: HANDED_IN })])).toBe('read New');
    expect(name([mod(1, 'a', [])])).toBeNull();
    expect(unitState(unit('x', 'X', 'dsd'))).toBe('skipped');
  });

  test('what changed since the last visit', () => {
    const now = (states: string[], over: Partial<StudentTestState> = {}, topics?: string[]) =>
      roadmap([mod(1, 'a', states.map((s, i) => unit(`${i}`, `U${i}`, s, topics && i === 0 ? { topics } : {})), over)]);
    const seen = (r: Roadmap) => remember(null, r);
    const from = (a: Roadmap, b: Roadmap) => changes(seen(a), b);
    const start = now(['oll', 'lll']);
    expect(changes(null, now(['ddd', 'ddd']))).toBeNull();        // a first visit
    expect(from(start, start)).toBeNull();
    expect(from(start, now(['dol', 'lll']))).toEqual({ unit: { id: 'unit:0', module: 1, steps: ['read'], finished: false, opened: null }, module: undefined });
    expect(from(now(['dol', 'lll']), now(['ddd', 'oll']))?.unit).toEqual({ id: 'unit:0', module: 1, steps: ['flashcards', 'quiz'], finished: true, opened: 'unit:1' });
    expect(from(start, now(['ssd', 'oll']))?.unit).toMatchObject({ finished: true, opened: 'unit:1' });
    // Reading a skipped unit after all is a step, but doesn't finish it a second time.
    expect(from(now(['ssd', 'oll']), now(['dsd', 'oll']))?.unit).toMatchObject({ steps: ['read'], finished: false });
    // Much was done elsewhere: only the last of it.
    expect(from(start, now(['ddd', 'ddd'], { state: 'open' }))?.unit).toMatchObject({ id: 'unit:1', opened: 'test' });
    // Faculty merged a unit into this one and its progress came along, or added a finished-looking one.
    expect(from(start, now(['ddd', 'oll'], {}, ['U0', 'More']))).toBeNull();
    expect(from(now(['ddd']), now(['ddd', 'ddd']))).toBeNull();
    // A finished module: when the test is handed in, once.
    const all = now(['ddd', 'ddd'], { state: 'open' });
    const handedIn = now(['ddd', 'ddd'], { state: 'marking', submitted_at: HANDED_IN });
    expect(from(all, handedIn)).toEqual({ module: 1 });
    expect(from(handedIn, now(['ddd', 'ddd'], { state: 'ready', submitted_at: HANDED_IN }))).toBeNull();
    // Another unit came after the test: finishing it is a unit, the module had its moment.
    const more = now(['ddd', 'ddd', 'oll'], { state: 'ready', submitted_at: HANDED_IN });
    const seenMore = remember(seen(handedIn), more);
    expect(changes(seenMore, now(['ddd', 'ddd', 'ddd'], { state: 'ready', submitted_at: HANDED_IN }))).toMatchObject({ unit: { finished: true, opened: null }, module: undefined });
    // Faculty took away the last unfinished unit of a module whose test was in: nobody did anything.
    expect(changes(remember(null, more), handedIn)).toBeNull();
    // An older copy of the roadmap, from this tab's cache, doesn't undo what another tab has shown.
    expect(changes(remember(seen(all), start), all)).toBeNull();
  });

  test('the line leaves and reaches stops without touching them', () => {
    const spots = [{ x: 60, y: 60, r: 39 }, { x: 300, y: 220, r: 39 }, { x: 60, y: 380, r: 46 }];
    const lines = roads(spots);
    expect(lines).toHaveLength(2);
    lines.forEach((d, i) => {
      const n = d.match(/-?[\d.]+/g)!.map(Number);
      expect(n).toHaveLength(8);
      expect(n.every(Number.isFinite)).toBe(true);
      expect(Math.abs(n[0] - spots[i].x)).toBeLessThanOrEqual(2);
      expect(n[1]).toBeGreaterThan(spots[i].y + spots[i].r);
      expect(n[7]).toBeLessThan(spots[i + 1].y - spots[i + 1].r);
    });
    expect(roads(spots)).toEqual(lines);                          // it doesn't shake at every render
    expect(roads(spots.slice(0, 1))).toEqual([]);
    expect(road(spots[0], { x: 60, y: 70, r: 39 }, 0)).not.toContain('NaN');
  });

  test('a doodle needs a plain word in the unit', () => {
    expect(doodleFor('Rectifiers', [])).toBe('diode');
    expect(doodleFor('Basics', ['History', 'Linked lists'])).toBe('list');
    expect(doodleFor('Matrices and vectors', [])).toBe('matrix');
    for (const [title, ...topics] of [['Junctions'], ['Cell division', 'Heap memory'], ['Treewidth'], ['Atomic transactions'], ['Unit 3', 'Introduction']]) {
      expect(doodleFor(title, topics)).toBeNull();
    }
  });
});

test.describe('Exam roadmap', () => {
  test('from the roadmap to the PDF and back with the keyboard, and the flashcards open', async ({ page }) => {
    const server = await serve(page, FRESH());
    const path = `/courses/${code()}/units/unit%3Au1`;
    let read = false;
    await page.route(apiPath(path), route => route.fulfill({ json: {
      id: 'unit:u1', title: 'Junctions', module_no: 1, read, pages: [{ document: 'Notes.pdf', file_url: `/pdfs/${code()}/notes.pdf`, first: 1, last: 2 }],
    } }));
    await page.route(apiPath(`${path}/read`), route => {
      read = true;
      server.data = roadmap([mod(1, 'Diodes', [unit('u1', 'Junctions', 'dol', { skip: 'open' }), unit('u2', 'Rectifiers', 'lll')]), FRESH().modules[1]]);
      server.data.rewards = { xp_total: 1210, streak_days: 7, active_today: true };
      return route.fulfill({ json: { ...server.data, step_reward: { step: 'read', xp_awarded: 10, xp_total: 1210, level: 4, streak_days: 7, new_badges: [], duplicate: false, capped: false } } });
    });
    await page.route(apiPath(`/pdfs/${code()}/notes.pdf`), route => route.fulfill({ body: notes, contentType: 'application/pdf' }));

    await page.goto(url('?exam=CAT1'));
    await expect(stop(page, 'Junctions')).toHaveAccessibleName('Unit 1: Junctions. You are here. Ready to start', { timeout: 15000 });
    await expect(stop(page, 'Rectifiers')).toHaveAccessibleName('Unit 2: Rectifiers. Locked');
    await expect(page.getByText('1,200 XP earned')).toBeVisible();
    await stop(page, 'Junctions').focus();
    await page.keyboard.press('Enter');
    await expect(card(page).getByRole('link', { name: 'Start reading' })).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(page.getByText('Diodes conduct one way.')).toBeVisible({ timeout: 20000 });
    await page.getByRole('button', { name: 'Done reading' }).click();

    await expect(page).toHaveURL(/\/roadmap\?exam=CAT1&unit=unit%3Au1$/);
    await expect(stop(page, 'Junctions')).toBeFocused();
    await expect(stop(page, 'Junctions')).toBeInViewport();
    await expect(stop(page, 'Junctions')).toHaveAccessibleName(/Flashcards next, 1 of 3 steps done/);
    await expect(page.getByText('17% of CAT1')).toBeVisible();
    await expect(page.getByText('0 of 2 units done, 17%')).toBeVisible();
    await expect(goOn(page)).toHaveAccessibleName(/Flashcards for “Junctions”/);
    // What it earned and the part of the ring, together and once.
    await expect(item(page, 'Junctions').getByText('10 XP for reading this unit')).toBeVisible();
    await expect(page.getByText('1,210 XP earned')).toBeVisible();
    await expect(page.getByText('7-day streak')).toBeVisible();
    await settle(page);
    expect(await played(page)).toEqual(['draw', 'stick']);
    await shots(page, 'read-done');

    // The step can be opened again, doesn't ask again, and goes back to the same roadmap.
    await page.keyboard.press('Enter');
    await expect(card(page).getByRole('link', { name: 'Go to flashcards' })).toBeFocused();
    await card(page).getByRole('link', { name: 'Read again' }).click();
    await expect(page.getByText('Diodes conduct one way.')).toBeVisible({ timeout: 20000 });
    await expect(page.getByRole('button', { name: 'Done reading' })).toHaveCount(0);
    await page.evaluate(() => { (window as any).played.length = 0; });
    await page.getByRole('link', { name: 'Back to the roadmap' }).click();
    await expect(page).toHaveURL(/\/roadmap\?exam=CAT1&unit=/);
    await expect(page.getByText('7-day streak')).toBeVisible();
    await expect(page.getByText('10 XP for reading')).toHaveCount(0);
    await settle(page);
    expect(await played(page)).toEqual([]);
  });

  test('a finished unit draws the line to the next one, once', async ({ page }) => {
    const server = await serve(page, HALF());
    await page.goto(url('?exam=CAT1'));
    await expect(stop(page, 'Rectifiers')).toHaveAccessibleName(/You are here.*Quiz next, 2 of 3 steps done/, { timeout: 15000 });
    await expect(page.locator('[data-road="walked"]')).toHaveCount(1);
    await settle(page);
    expect(await played(page)).toEqual([]);                       // the first visit just shows how things are
    await shots(page, 'half-way');

    // The quiz is finished; back on the roadmap by its link.
    server.data.modules[0] = mod(1, 'Diodes', [unit('u1', 'Junctions', 'ddd'), unit('u2', 'Rectifiers', 'ddd', { last_at: '2026-12-21T09:00:00Z' }), unit('u3', 'Zener diodes', 'oll'), unit('u4', 'Clippers and clampers', 'lll')]);
    await page.goto(url('?exam=CAT1&unit=unit%3Au2'));
    await expect(stop(page, 'Zener diodes')).toBeFocused({ timeout: 15000 });
    await expect(stop(page, 'Zener diodes')).toHaveAccessibleName(/You are here/);
    await expect(status(page)).toHaveText('“Rectifiers” is finished. “Zener diodes” is open now.');
    await expect(page.locator('[data-road="walked"]')).toHaveCount(2);
    // It doesn't stand in the way: the next step can be opened while it plays.
    await page.keyboard.press('Enter');
    await expect(card(page).getByRole('link', { name: 'Start reading' })).toBeFocused();
    await page.keyboard.press('Escape');
    await settle(page);
    expect([...new Set(await played(page))].sort()).toEqual(['appear', 'draw', 'land', 'opens', 'unlocks']);

    await page.reload();
    await expect(stop(page, 'Zener diodes')).toHaveAccessibleName(/You are here/, { timeout: 15000 });
    await settle(page);
    expect(await played(page)).toEqual([]);
    await expect(status(page)).toBeEmpty();
    // Another view of the same units doesn't play it either.
    await page.getByRole('button', { name: 'By module' }).click();
    await expect(stop(page, 'BJT')).toBeVisible();
    expect(await played(page)).toEqual([]);
  });

  test('handing in the test finishes the module, with one bigger moment', async ({ page }) => {
    const units = () => [unit('u1', 'Junctions', 'ddd'), unit('u2', 'Rectifiers', 'ddd')];
    const server = await serve(page, roadmap([mod(1, 'Diodes', units(), { state: 'open', questions: 14, marks: 40 }), mod(2, 'Transistors', [unit('u3', 'BJT', 'oll')])]));
    await page.goto(url());
    await expect(page.getByText('2 of 2 units done, 100%')).toBeVisible({ timeout: 15000 });
    await expect(page.getByText('Finished', { exact: true })).toHaveCount(0);
    await settle(page);

    server.data = roadmap([mod(1, 'Diodes', units(), { state: 'marking', questions: 14, marks: 40, submitted_at: HANDED_IN }), mod(2, 'Transistors', [unit('u3', 'BJT', 'oll')])]);
    await page.reload();
    await expect(page.getByText('Finished', { exact: true })).toBeInViewport({ timeout: 15000 });
    await expect(status(page)).toHaveText('Module 1 is finished.');
    // The confetti lets every click through.
    await page.getByRole('button', { name: 'Hide units of Module 1' }).click();
    await expect(stop(page, 'Junctions')).toHaveCount(0);
    await page.getByRole('button', { name: 'Show units of Module 1' }).click();
    await settle(page);
    expect([...new Set(await played(page))].sort()).toEqual(['burst', 'puff', 'stamp']);
    await expect(page.locator('[class*="confetti"]')).toHaveCount(0, { timeout: 8000 });
    expect(await page.getByText('Finished', { exact: true }).count()).toBe(1); // the stamp stays

    // The marks come later: that is no new moment. A folded module stays folded.
    await page.getByRole('button', { name: 'Hide units of Module 1' }).click();
    server.data.modules[0].test = testState({ state: 'ready', questions: 14, marks: 40, score: 31, submitted_at: HANDED_IN });
    await page.reload();
    await expect(page.getByRole('button', { name: 'Show units of Module 1' })).toHaveAttribute('aria-expanded', 'false', { timeout: 15000 });
    await settle(page);
    expect(await played(page)).toEqual([]);
    // A link to one of its units doesn't fail on it, and the units come back.
    await page.getByRole('button', { name: 'Show units of Module 1' }).click();
    await expect(stop(page, 'Module test of module 1')).toHaveAccessibleName(/31 out of 40/);
  });

  test('with reduced motion everything is there at once', async ({ page }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' });
    const units = (last: string) => [unit('u1', 'Junctions', 'ddd'), unit('u2', 'Rectifiers', last), unit('u3', 'Zener diodes', last === 'ddd' ? 'oll' : 'lll')];
    const server = await serve(page, roadmap([mod(1, 'Diodes', units('ddo')), mod(2, 'Transistors', [unit('u4', 'BJT', 'ddd')], { state: 'open' })]));
    await page.goto(url());
    await expect(stop(page, 'Rectifiers')).toBeVisible({ timeout: 15000 });
    server.data = roadmap([mod(1, 'Diodes', units('ddd')), mod(2, 'Transistors', [unit('u4', 'BJT', 'ddd')], { state: 'marking', submitted_at: HANDED_IN })]);
    await page.reload();
    await expect(page.getByText('Finished', { exact: true })).toBeVisible({ timeout: 15000 });
    await expect(page.locator('[data-road="walked"]')).toHaveCount(3);
    expect(await page.evaluate(() => document.getAnimations().length)).toBe(0);
    await page.waitForTimeout(600);
    expect(await played(page)).toEqual([]);
    for (const bits of await page.locator('[class*="confetti"]').all()) await expect(bits).toBeHidden();
  });
});

test.describe('Once, not at every visit', () => {
  const at = (states: string, next = 'lll', topics = ['Junctions']) =>
    roadmap([mod(1, 'Diodes', [unit('u1', 'Junctions', states, { topics }), unit('u2', 'Rectifiers', next)])]);
  const open = async (page: Page, query = '') => {
    await page.goto(url(query));
    await expect(stop(page, 'Junctions')).toBeVisible({ timeout: 15000 });
    await settle(page);
    return played(page);
  };

  test('finished in another tab: shown there, or here when somebody looks', async ({ page, context }) => {
    const server = await serve(page, at('oll'));
    await open(page);
    // The page is open while the step is finished elsewhere: it shows when the roadmap is fetched again.
    server.data = at('dol');
    await page.clock.install();
    await page.clock.fastForward('01:00');
    await page.evaluate(() => window.dispatchEvent(new Event('visibilitychange')));
    await expect(stop(page, 'Junctions')).toHaveAccessibleName(/Flashcards next/);
    await expect(status(page)).toHaveText('Junctions: reading done.');
    // A second tab has nothing left to show, and neither has this one after the second tab showed the rest.
    const other = await context.newPage();
    await serve(other, server.data);
    expect(await open(other)).toEqual([]);
    server.data = at('ddd', 'oll');
    await other.unrouteAll();
    await serve(other, server.data);
    await other.reload();
    await expect(status(other)).toHaveText(/“Junctions” is finished/, { timeout: 15000 });
    await page.reload();
    await expect(stop(page, 'Rectifiers')).toHaveAccessibleName(/You are here/, { timeout: 15000 });
    await expect(status(page)).toBeEmpty();
  });

  test('several steps since the last visit are one moment', async ({ page }) => {
    const server = await serve(page, at('dol'));
    expect(await open(page)).toEqual([]);
    server.data = at('ddd', 'oll');
    // Two parts of the ring, the line with its second stroke, the tick, and the next stop with its number and label.
    expect((await open(page)).sort()).toEqual(['appear', 'appear', 'draw', 'draw', 'draw', 'draw', 'land', 'opens', 'unlocks']);
    expect(await open(page)).toEqual([]);
  });

  test('changes by faculty are shown without a fuss', async ({ page }) => {
    const server = await serve(page, at('oll'));
    await open(page);
    server.data = at('ddd', 'oll', ['Junctions', 'Ohmic contacts']); // merged with a unit that was finished
    expect(await open(page)).toEqual([]);
    server.data = roadmap([mod(1, 'Diodes', [...server.data.modules[0].units, unit('new', 'Added', 'ddd')])]);
    expect(await open(page)).toEqual([]);
    await expect(status(page)).toBeEmpty();
  });

  test('two students in one browser each have their own', async ({ page }) => {
    const server = await serve(page, at('dol'));
    await open(page);
    // Another account that has done more. For it this is a first visit.
    server.data = at('ddd', 'oll');
    await page.evaluate(() => {
      const session = JSON.parse(localStorage.getItem('uniauth')!);
      localStorage.setItem('uniauth', JSON.stringify({ ...session, state: { ...session.state, user: { ...session.state.user, email: 'someone.else@test.edu' } } }));
    });
    expect(await open(page)).toEqual([]);
  });

  for (const how of ['blocked', 'full'] as const) {
    test(`with storage ${how} the page works and a visit stays quiet`, async ({ page }) => {
      const errors: string[] = [];
      page.on('pageerror', e => errors.push(e.message));
      const server = await serve(page, at('oll'));
      if (how === 'full') await open(page); // what is stored from before must not play again and again
      await page.addInitScript(mode => {
        const { getItem, setItem } = Storage.prototype;
        Storage.prototype.getItem = function (key) { if (mode === 'blocked' && key.startsWith('roadmap')) throw new DOMException('no', 'SecurityError'); return getItem.call(this, key); };
        Storage.prototype.setItem = function (key, value) { if (key.startsWith('roadmap')) throw new DOMException('no', 'QuotaExceededError'); return setItem.call(this, key, value); };
      }, how);
      server.data = at('dol');
      const first = await open(page);
      expect(first).toEqual(how === 'full' ? ['draw'] : []);
      expect(await open(page)).toEqual([]);
      await expect(stop(page, 'Junctions')).toHaveAccessibleName(/Flashcards next/);
      expect(errors).toEqual([]);
    });
  }
});

test.describe('A stop’s card', () => {
  test('topics, steps, keyboard and a locked stop', async ({ page }) => {
    await serve(page, HALF());
    await page.goto(url('?exam=CAT1'));
    await expect(stop(page, 'Rectifiers')).toBeVisible({ timeout: 15000 });
    // In reading order: every stop is one tab further.
    await stop(page, 'Junctions').focus();
    await page.keyboard.press('Tab');
    await expect(stop(page, 'Rectifiers')).toBeFocused();
    await page.keyboard.press('Enter');
    const slip = card(page);
    await expect(slip).toHaveAccessibleName('Rectifiers');
    await expect(slip).toContainText('Unit 2 of 4 in Module 1: Diodes');
    await expect(slip.getByRole('list').first()).toContainText('Rectifiers');
    await expect(slip.getByRole('list', { name: 'Steps' }).getByRole('listitem')).toHaveText([/Read: Done/, /Flashcards: Done/, /Quiz: Next/]);
    await expect(slip.getByRole('link', { name: 'Read again' })).toHaveAttribute('href', /\/read\?unit=unit%3Au2&exam=CAT1$/);
    await expect(slip.getByRole('link', { name: 'See your scoreboard' })).toHaveAttribute('href', /\/flashcards\?unit=unit%3Au2&exam=CAT1$/);
    await expect(slip.getByRole('link', { name: 'Take the quiz' })).toHaveAttribute('href', new RegExp(`^/student/quiz\\?course=${code()}&unit=unit%3Au2&exam=CAT1$`));
    await expect(slip.getByRole('link', { name: 'Take the quiz' })).toBeFocused();
    // The page behind can't be reached with Tab.
    for (let i = 0; i < 9; i++) {
      await page.keyboard.press('Tab');
      expect(await page.evaluate(() => document.activeElement === document.body || !!document.activeElement?.closest('dialog'))).toBe(true);
    }
    await page.keyboard.press('Escape');
    await expect(slip).toHaveCount(0);
    await expect(stop(page, 'Rectifiers')).toBeFocused();
    await shots(page, 'closed');
    await page.setViewportSize({ width: 1280, height: 900 });

    // Another stop opens with one click, although a card is open.
    await stop(page, 'Rectifiers').click();
    await expect(card(page)).toHaveAccessibleName('Rectifiers');
    await stop(page, 'Clippers and clampers').click({ force: true });
    await expect(card(page)).toHaveAccessibleName('Clippers and clampers');
    await expect(card(page)).toContainText('Locked. Finish “Rectifiers” and “Zener diodes” first.');
    await expect(card(page).getByRole('link')).toHaveCount(0);
    // It leads to what has to be finished, and focus goes back to that stop, not to the first one.
    await card(page).getByRole('button', { name: 'Go to Rectifiers' }).press('Enter');
    await expect(card(page)).toHaveAccessibleName('Rectifiers');
    await card(page).getByRole('button', { name: 'Close' }).click();
    await expect(stop(page, 'Rectifiers')).toBeFocused();
    // And beside everything it just closes.
    await stop(page, 'Junctions').click();
    await expect(card(page).getByRole('link', { name: 'Take the quiz again' })).toBeVisible();
    await page.mouse.click(5, 5);
    await expect(card(page)).toHaveCount(0);
  });

  test('on a phone it comes from the bottom and the page behind it stays put', async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 640 });
    await serve(page, HALF());
    await page.goto(url('?exam=CAT1&unit=unit%3Au2'));
    await expect(stop(page, 'Rectifiers')).toBeFocused({ timeout: 15000 });
    await stop(page, 'Rectifiers').click();
    await page.waitForTimeout(400);
    const box = (await card(page).boundingBox())!;
    expect([box.x, box.width, Math.round(box.y + box.height)]).toEqual([0, 360, 640]);
    const y = await page.evaluate(() => window.scrollY);
    await page.mouse.move(180, 60);
    await page.mouse.wheel(0, 500);
    await page.waitForTimeout(300);
    expect(await page.evaluate(() => window.scrollY)).toBe(y);
    for (const control of await card(page).locator('a, button').all()) expect((await control.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    await page.mouse.click(180, 20);
    await expect(card(page)).toHaveCount(0);
    await page.mouse.wheel(0, 200);
    await expect.poll(() => page.evaluate(() => window.scrollY)).not.toBe(y);
  });

  test('a skipped unit says so, and its steps can still be done', async ({ page }) => {
    await serve(page, roadmap([mod(1, 'Diodes', [unit('u1', 'Junctions', 'ssd'), unit('u2', 'Rectifiers', 'oll', { skip: 'started' }), unit('u3', 'Zener diodes', 'ddd')])]));
    await page.goto(url());
    await expect(stop(page, 'Junctions')).toHaveAccessibleName(/Skipped: you already knew this/, { timeout: 15000 });
    await expect(stop(page, 'Zener diodes')).toHaveAccessibleName(/Done$/);
    await expect(item(page, 'Junctions').locator('[data-part="skipped"]')).toHaveCount(2);
    await expect(item(page, 'Junctions').locator('[data-part="done"]')).toHaveCount(1);
    await expect(page.getByText('2 of 3 units done, 67%')).toBeVisible();
    await shots(page, 'skipped');
    await stop(page, 'Junctions').click();
    await expect(card(page).getByRole('list', { name: 'Steps' }).getByRole('listitem')).toHaveText([/Read: Skipped/, /Flashcards: Skipped/, /Quiz: Done/]);
    await expect(card(page).getByRole('link', { name: 'Read it anyway' })).toHaveAttribute('href', /\/read\?unit=unit%3Au1$/);
    await expect(card(page).getByRole('link', { name: 'Do the flashcards' })).toHaveAttribute('href', /\/flashcards\?unit=unit%3Au1$/);
    await page.keyboard.press('Escape');
    await stop(page, 'Rectifiers').click();
    await expect(card(page).getByRole('link', { name: 'Finish the quiz to skip: Rectifiers' })).toHaveAttribute('href', /unit=unit%3Au2&skip=1$/);
  });
});

test.describe('The module test on the path', () => {
  const units = [unit('u1', 'Junctions', 'ddd'), unit('u2', 'Rectifiers', 'ddd')];
  const cases: [string, Partial<StudentTestState>, RegExp, string | null, RegExp][] = [
    ['open', { state: 'open', questions: 14, marks: 40 }, /14 questions, 40 marks\. You take it once\./, 'Take the module test', /^Continue: Take the test of Module 1$/],
    ['in progress', { state: 'in_progress', questions: 14, marks: 40 }, /You’ve started\. Your answers are saved\./, 'Go on with the test', /^Continue: Go on with the test of Module 1$/],
    ['making', { state: 'making' }, /Not ready yet\. It opens here once your faculty publishes it\./, null, /The test of Module 1 opens here once your faculty publishes it/],
    ['marking', { state: 'marking', marks: 40, submitted_at: HANDED_IN }, /Handed in\. It’s being marked\./, 'See how far it is', /You’ve finished everything for CAT1/],
    ['ready', { state: 'ready', marks: 40, score: 31, unmarked: 2, submitted_at: HANDED_IN }, /31 out of 40 so far\./, 'Open your report card', /You’ve finished everything for CAT1/],
  ];
  for (const [name, state, text, link, next] of cases) {
    test(name, async ({ page }) => {
      await serve(page, roadmap([mod(1, 'Diodes', units, state)]));
      await page.goto(url('?exam=CAT1'));
      const goal = stop(page, 'Module test');
      await expect(goal).toHaveAccessibleName(text, { timeout: 15000 });
      await expect(page.getByText('100% of CAT1')).toBeVisible();
      if (next.source.startsWith('^')) await expect(goOn(page)).toHaveAccessibleName(next);
      else {
        await expect(page.getByText(next)).toBeVisible();
        await expect(goOn(page)).toHaveCount(0);
      }
      await goal.click();
      await expect(card(page)).toContainText(text);
      if (link) await expect(card(page).getByRole('link', { name: link })).toHaveAttribute('href', `/student/courses/${code()}/module-test/1`);
      else await expect(card(page).getByRole('link')).toHaveCount(0);
      if (name === 'ready') {
        await expect(card(page)).toContainText('2 answers aren’t marked yet.');
        await page.keyboard.press('Escape');
        await shots(page, 'finished-module');
      }
    });
  }

  test('locked', async ({ page }) => {
    await serve(page, HALF());
    await page.goto(url('?exam=CAT1'));
    await expect(stop(page, 'Module test of module 1')).toHaveAccessibleName(/Locked\. Finish every unit of this module first\./, { timeout: 15000 });
    await stop(page, 'Module test of module 1').click();
    await expect(card(page)).toContainText('3 of 4 are left.');
    await card(page).getByRole('button', { name: 'Go to Rectifiers' }).click();
    await expect(card(page)).toHaveAccessibleName('Rectifiers');
    await page.keyboard.press('Escape');
    await expect(stop(page, 'Module test of module 2')).toHaveAccessibleName(/Finish “BJT” first/);
  });
});

test.describe('Finding your place', () => {
  const FORTY = () => roadmap([mod(1, 'Everything about semiconductors', Array.from({ length: 40 }, (_, i) =>
    unit(`n${i}`, i % 7 === 3 ? `Unit with a rather long name about the small-signal behaviour of amplifiers ${i + 1}` : `Unit name ${i + 1}`, i < 20 ? 'ddd' : i === 20 ? 'dol' : 'lll')))]);

  test('40 units on a phone', async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 740 });
    await serve(page, FORTY());
    await page.goto(url());
    await expect(stop(page, 'Unit name 21')).toBeVisible({ timeout: 15000 });
    await expect(page.locator('[data-road]')).toHaveCount(40);
    await expect(page.locator('[data-road="walked"]')).toHaveCount(20);
    expect(await wide(page)).toBeLessThanOrEqual(0);
    // The current stop is far down: the button leads there and goes away.
    const back = page.getByRole('button', { name: 'Back to my place' });
    await back.click();
    await expect(stop(page, 'Unit name 21')).toBeFocused();
    await expect(stop(page, 'Unit name 21')).toBeInViewport({ ratio: 1 });
    await expect(back).toHaveCount(0);
    // Scrolling moves what is painted; there is next to nothing to work out again.
    const cdp = await page.context().newCDPSession(page);
    await cdp.send('Performance.enable');
    /** Seconds spent on working out styles and layout since the page was opened. */
    const work = async () => (await cdp.send('Performance.getMetrics')).metrics.filter(m => /^(Layout|RecalcStyle)Duration$/.test(m.name)).reduce((sum, m) => sum + m.value, 0);
    await page.waitForTimeout(1200); // the smooth scroll has to end
    await page.mouse.move(180, 400);
    await page.mouse.wheel(0, 900);
    await expect(back).toBeVisible();
    await page.waitForTimeout(500);
    const [before, y] = [await work(), await page.evaluate(() => window.scrollY)];
    for (let i = 0; i < 30; i++) { await page.mouse.wheel(0, 60); await page.waitForTimeout(16); }
    expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(y + 800);
    const perStep = (await work() - before) * 1000 / 30;
    console.log(`Style and layout for each step of a scroll: ${perStep.toFixed(2)} ms`);
    expect(perStep).toBeLessThan(8);                              // half of a frame
    await shots(page, 'forty');
  });

  test('the line follows the stops at every width, text size and after turning the phone', async ({ page }) => {
    await serve(page, roadmap([mod(1, 'Diodes', [unit('u1', 'Junctions', 'ddd'), unit('u2', 'A unit with a name that is so long that it takes several lines on a phone, electroencephalographically', 'oll'), unit('u3', 'Zener diodes', 'lll')]),
      mod(2, 'One unit', [unit('u4', 'BJT', 'oll')])]));
    /** The largest distance between an end of a line and the stop it belongs to. */
    const off = () => page.evaluate(() => Math.max(...[...document.querySelectorAll('[aria-labelledby^="module-"]')].flatMap(section => {
      const spots = [...section.querySelectorAll('[data-spot]')].map(s => s.getBoundingClientRect());
      return [...section.querySelectorAll('[data-road]')].flatMap((g, i) => {
        const line = g.querySelector('path')!;
        const m = line.getScreenCTM()!;
        const [a, b] = [line.getPointAtLength(0), line.getPointAtLength(line.getTotalLength())].map(p => p.matrixTransform(m));
        return [Math.hypot(a.x - (spots[i].left + spots[i].width / 2), a.y - spots[i].bottom), Math.hypot(b.x - (spots[i + 1].left + spots[i + 1].width / 2), b.y - spots[i + 1].top)];
      });
    })));
    await page.goto(url());
    await expect(stop(page, 'Junctions')).toBeVisible({ timeout: 15000 });
    await expect(page.locator('[data-road]')).toHaveCount(4);
    for (const [width, height] of [[1280, 900], [768, 1024], [641, 900], [360, 740], [740, 360], [320, 600]]) {
      await page.setViewportSize({ width, height });
      await page.waitForTimeout(150);
      expect(await wide(page), `${width} px`).toBeLessThanOrEqual(0);
      expect(await off(), `${width} px`).toBeLessThan(12);
      for (const s of await page.locator('[data-stop]').all()) expect((await s.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    }
    await page.setViewportSize({ width: 360, height: 740 });
    await page.addStyleTag({ content: 'html { font-size: 200% }' });
    await page.waitForTimeout(150);
    expect(await wide(page)).toBeLessThanOrEqual(0);
    expect(await off()).toBeLessThan(12);
    await stop(page, 'Junctions').click();
    expect(await wide(page)).toBeLessThanOrEqual(0);
    await expect(card(page).getByRole('link', { name: 'Read again' })).toBeInViewport();
  });

  test('nothing jumps after the roadmap has loaded', async ({ page }) => {
    await serve(page, HALF());
    await page.addInitScript(() => {
      (window as any).shift = 0;
      new PerformanceObserver(list => { for (const e of list.getEntries() as any[]) if (!e.hadRecentInput) (window as any).shift += e.value; }).observe({ type: 'layout-shift', buffered: true });
    });
    await page.goto(url());
    await expect(stop(page, 'Junctions')).toBeVisible({ timeout: 15000 });
    await page.evaluate(() => { (window as any).shift = 0; });
    await settle(page);
    expect(await page.evaluate(() => (window as any).shift)).toBeLessThan(0.01);
  });

  test('an unconfirmed exam points to the roadmap by module', async ({ page }) => {
    await serve(page, FRESH());
    await page.goto(url());
    await expect(stop(page, 'BJT')).toBeVisible({ timeout: 15000 });
    await expect(page.getByText('0% of the course')).toBeVisible();
    await shots(page, 'fresh');
    await page.getByRole('button', { name: 'CAT1' }).click();
    await expect(stop(page, 'BJT')).toHaveCount(0);
    await expect(stop(page, 'Module test')).toHaveAccessibleName(/Locked/);
    await expect(goOn(page)).toHaveAttribute('href', /\/read\?unit=unit%3Au1&exam=CAT1$/);
    await page.getByRole('button', { name: 'CAT2' }).click();
    await expect(page.getByText('The portions for CAT2 aren’t confirmed yet')).toBeVisible();
    await expect(page.getByText('1,200 XP earned')).toBeVisible();
    await page.getByRole('button', { name: 'See the roadmap by module' }).click();
    await expect(stop(page, 'Junctions')).toBeVisible();
    await expect(stop(page, 'BJT')).toBeVisible();
  });

  test('a link to a finished unit goes to what follows it, and modules without units and empty courses say so', async ({ page }) => {
    const server = await serve(page, roadmap([mod(1, 'Diodes', [unit('u1', 'Junctions', 'ddd'), unit('u2', 'Rectifiers', 'oll')]), mod(3, 'Later', [])]));
    await page.goto(url('?unit=unit%3Au1'));
    await expect(stop(page, 'Rectifiers')).toBeFocused({ timeout: 15000 });
    await expect(page.getByText('No units yet.')).toBeVisible();
    server.data = roadmap([mod(1, 'Diodes', [])]);
    await page.reload();
    await expect(page.getByText('No units here yet')).toBeVisible({ timeout: 15000 });
    await page.route(apiPath(`/courses/${code()}/roadmap`), route => route.fulfill({ status: 500, json: { detail: 'Internal server error' } }));
    await page.reload();
    await expect(page.locator('main').getByRole('alert')).toBeVisible({ timeout: 20000 });
    await page.unroute(apiPath(`/courses/${code()}/roadmap`));
    server.data = FRESH();
    await serve(page, server.data);
    await page.getByRole('button', { name: 'Try again' }).click();
    await expect(stop(page, 'Junctions')).toBeVisible();
  });
});
