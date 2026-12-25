import { test, expect } from '@playwright/test';
import { apiPath, loadRun, shots } from './support';

const source = { document_id: 'document:n', document: 'Notes.pdf', page: 4, quote: 'A diode conducts current in one direction only' };

test.use({ actionTimeout: 30_000 });

test('faculty go through what students reported', async ({ page }) => {
  const { code } = loadRun().courses[0];
  const unit = { id: 'unit:a', title: 'Junctions and rectifiers' };
  let reports = [
    { item: { id: 'unit_item:q', topic: 'Junctions', question: 'Which way does current flow through a diode that is forward biased?', options: ['From anode to cathode', 'From cathode to anode', 'Both ways', 'Not at all'], correct_index: 1, explanation: 'See the notes.', difficulty: 'easy', source, edited: false },
      unit, reports: 13, reasons: [{ reason: 'wrong_answer', count: 11 }, { reason: 'ambiguous', count: 2 }],
      notes: ['It should be A, the notes say so on page 4.', 'The options are the wrong way round I think'], wordings: ['In a phone charger, which way does current flow through a diode that is forward biased?'] },
    { item: { id: 'unit_item:c', topic: 'Rectifiers', question: 'What does a rectifer do?', answer: 'Turns AC into DC', round: 1, source, edited: false },
      unit, reports: 1, reasons: [{ reason: 'typo', count: 1 }], notes: [], wordings: [] },
    { item: { id: 'unit_item:d', topic: 'Rectifiers', question: 'What is ripple?', answer: 'What is left of the AC', round: 2, source, edited: false },
      unit, reports: 1, reasons: [{ reason: 'unclear', count: 1 }], notes: [], wordings: [] },
  ];
  const calls: string[] = [];
  const without = (id: string) => { reports = reports.filter(r => r.item.id !== id); };
  await page.route(apiPath(`/courses/${code}/units`), route => route.fulfill({ json: { documents: [], topic_pages: {}, modules: [] } }));
  await page.route(apiPath(`/courses/${code}/exams`), route => route.fulfill({ json: { modules: [], exams: [] } }));
  await page.route(apiPath(`/courses/${code}/reports`), route => route.fulfill({ json: reports }));
  await page.route(apiPath(`/courses/${code}/reports/unit_item%3Ad/dismiss`), route => {
    calls.push('dismiss');
    without('unit_item:d');
    return route.fulfill({ json: reports });
  });
  await page.route(url => url.pathname.startsWith(`/courses/${code}/units/unit%3Aa/items/`), route => {
    const id = decodeURIComponent(route.request().url().split('/').at(-1)!);
    calls.push(`${route.request().method()} ${id} ${route.request().postDataJSON()?.question ?? ''}`.trim());
    without(id);
    return route.fulfill({ json: { status: 'ready', error: null, outdated: false, cards: [], questions: [] } });
  });

  await page.goto(`/faculty/course/${code}?tab=roadmap`);
  await expect(page.getByRole('tab', { name: 'Roadmap 3 reported' })).toBeVisible({ timeout: 15000 });
  const section = page.getByRole('region', { name: 'Reported by students' });
  const [question, card, last] = ['Which way', 'rectifer', 'ripple'].map(text => section.getByRole('listitem').filter({ has: page.getByRole('button', { name: new RegExp(`^Edit: .*${text}`) }) }));
  await expect(question.getByRole('heading', { name: '13 reports' })).toBeAttached();
  await expect(question).toContainText('It should be A, the notes say so on page 4.');
  await expect(question).toContainText('In a phone charger');
  await shots(page, 'faculty-reports');

  await card.getByRole('button', { name: 'Edit' }).click();
  await section.getByRole('textbox', { name: 'Question' }).fill('What does a rectifier do?');
  await shots(page, 'faculty-reports-edit');
  await section.getByRole('button', { name: 'Save' }).click();
  await expect(page.getByText('Saved. Students get the corrected card.')).toBeVisible();
  await expect(page.getByRole('tab', { name: 'Roadmap 2 reported' })).toBeVisible();

  await question.getByRole('button', { name: 'Remove' }).click();
  await page.getByRole('dialog', { name: 'Remove this question?' }).getByRole('button', { name: 'Remove' }).click();
  await expect(question).toHaveCount(0);
  await last.getByRole('button', { name: 'Dismiss reports' }).click();
  await expect(section.getByText('Nothing reported.')).toBeVisible();
  await expect(page.getByRole('tab', { name: 'Roadmap', exact: true })).toBeVisible();
  expect(calls).toEqual(['PUT unit_item:c What does a rectifier do?', 'DELETE unit_item:q', 'dismiss']);
  await shots(page, 'faculty-reports-none');
});
