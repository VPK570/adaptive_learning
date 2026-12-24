import { test, expect, type Page, type WebSocketRoute } from '@playwright/test';
import { apiPath, loadRun } from './support';

type Query = { question: string; course_code: string; session_id: string };

/** Stands in for the tutor's WebSocket, so no model is called. Returns everything the page sent. */
async function mockTutor(page: Page, answer: (ws: WebSocketRoute, query: Query, turn: number) => void) {
  const sent: { type: string; data?: Query }[] = [];
  let turn = 0;
  await page.routeWebSocket(url => url.pathname === '/query/ws', (ws) => {
    ws.onMessage((raw) => {
      const msg = JSON.parse(String(raw));
      sent.push(msg);
      if (msg.type === 'query') answer(ws, msg.data, ++turn);
    });
    ws.send(JSON.stringify({ type: 'auth_ok' }));
  });
  return sent;
}

const send = (ws: WebSocketRoute, ...messages: object[]) => messages.forEach(m => ws.send(JSON.stringify(m)));
const conversation = (page: Page) => page.getByRole('region', { name: 'Conversation', exact: true });

async function openChat(page: Page) {
  await page.goto(`/student/courses/${loadRun().courses[0].code}`);
  await expect(conversation(page).getByRole('heading', { name: 'What do you want to understand?' })).toBeVisible({ timeout: 10000 });
}

async function ask(page: Page, question: string) {
  await page.getByRole('textbox', { name: 'Ask a question' }).fill(question);
  await page.getByRole('button', { name: 'Send message' }).click();
}

test.describe('Student Chat', () => {
  test('answer streams in, with math and sources', async ({ page }) => {
    const sent = await mockTutor(page, ws => send(ws,
      { type: 'content', content: 'Binary search halves ' },
      { type: 'content', content: 'the range, so it takes $\\log_2 n$ steps.' },
      { type: 'metadata', verified: true, cited_sources: [{ source_title: 'Lecture 3', page: 7 }] },
      { type: 'done', message_id: 'e2e-answer' },
    ));
    await openChat(page);
    await ask(page, 'How fast is binary search?');

    const chat = conversation(page);
    await expect(chat.getByText('How fast is binary search?')).toBeVisible();
    await expect(chat.getByText(/Binary search halves the range/)).toBeVisible();
    await expect(chat.locator('.katex').first()).toBeVisible();
    await expect(chat.getByText('Lecture 3, page 7')).toBeVisible();
    await expect(chat.getByRole('button', { name: 'Try another answer' })).toBeVisible();
    await expect(chat.getByRole('button', { name: 'Helpful', exact: true })).toBeVisible();
    await expect(page.getByRole('textbox', { name: 'Ask a question' })).toHaveValue('');
    expect(sent[0]).toMatchObject({
      type: 'query', data: { question: 'How fast is binary search?', course_code: loadRun().courses[0].code },
    });
    expect(sent[0].data?.session_id).toBeTruthy();
  });

  test('the last question can be reworded and asked again', async ({ page }) => {
    const deleted: string[] = [];
    await page.route(apiPath('/chat/message/e2e-answer-1'), route => {
      deleted.push(route.request().method());
      return route.fulfill({ json: { status: 'success' } });
    });
    const sent = await mockTutor(page, (ws, query, turn) => send(ws,
      { type: 'content', content: `About ${query.question}` }, { type: 'done', message_id: `e2e-answer-${turn}` }));
    await openChat(page);
    await ask(page, 'heeps');
    const chat = conversation(page);
    await expect(chat.getByText('About heeps')).toBeVisible();
    await chat.getByRole('button', { name: 'Edit', exact: true }).click();
    const box = chat.getByRole('textbox', { name: 'Edit your question' });
    await expect(box).toHaveValue('heeps');
    await box.fill('heaps');
    await box.press('Enter');
    await expect(chat.getByText('About heaps')).toBeVisible();
    await expect(chat.getByText('About heeps')).toBeHidden(); // replaced, not added
    expect(deleted).toEqual(['DELETE']);
    expect(sent.map(m => m.data?.question)).toEqual(['heeps', 'heaps']);
  });

  test('stop button ends the answer and keeps what arrived', async ({ page }) => {
    const sent = await mockTutor(page, ws => send(ws, { type: 'content', content: 'The first half of an answer' }));
    await openChat(page);
    await ask(page, 'Explain heaps');

    const chat = conversation(page);
    await expect(chat.getByText('The first half of an answer')).toBeVisible();
    await expect(page.getByRole('button', { name: 'New chat', exact: true })).toBeDisabled();
    await page.getByRole('button', { name: 'Stop generating' }).click();

    await expect(chat.getByText('Stopped', { exact: true })).toBeVisible();
    await expect(chat.getByText('The first half of an answer')).toBeVisible();
    await expect(chat.getByRole('button', { name: 'Try another answer' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Send message' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'New chat', exact: true })).toBeEnabled();
    await expect.poll(() => sent.map(m => m.type)).toEqual(['query', 'cancel']);
  });

  test('a stopped answer takes the id it was saved under', async ({ page }) => {
    await page.routeWebSocket(url => url.pathname === '/query/ws', (ws) => {
      ws.onMessage((raw) => {
        const { type } = JSON.parse(String(raw));
        if (type === 'query') send(ws, { type: 'content', content: 'The first half of an answer' });
        if (type === 'cancel') send(ws, { type: 'content', content: ' that must not show' }, { type: 'stopped', message_id: 'e2e-stopped' });
      });
      send(ws, { type: 'auth_ok' });
    });
    await openChat(page);
    await ask(page, 'Explain heaps');
    const chat = conversation(page);
    await expect(chat.getByText('The first half of an answer')).toBeVisible();
    await page.getByRole('button', { name: /^Stop/ }).click();
    await expect(chat.getByText('Stopped', { exact: true })).toBeVisible();
    await expect(chat.getByRole('button', { name: 'Helpful', exact: true })).toBeVisible(); // only saved answers take feedback
    await expect(chat.getByText('that must not show')).toBeHidden();
  });

  test('chat taken over by another tab can be continued here', async ({ page }) => {
    const sent = await mockTutor(page, (ws, _query, turn) => {
      if (turn === 1) void ws.close({ code: 4000, reason: 'replaced' });
      else send(ws, { type: 'content', content: 'Answered in this tab.' }, { type: 'done', message_id: 'e2e-answer' });
    });
    await openChat(page);
    await ask(page, 'What is a graph?');

    const chat = conversation(page);
    await expect(chat.getByRole('alert')).toContainText('Chat was opened in another tab or window.');
    expect(sent).toHaveLength(1); // never reconnects by itself: the two tabs would fight
    await chat.getByRole('button', { name: 'Continue here' }).click();

    await expect(chat.getByText('Answered in this tab.')).toBeVisible();
    await expect(chat.getByRole('alert')).toBeHidden();
    await expect(chat.getByText('What is a graph?')).toHaveCount(1);
    expect(sent.map(m => m.data?.question)).toEqual(['What is a graph?', 'What is a graph?']);
  });

  test('failed answer shows the error and can be retried', async ({ page }) => {
    await mockTutor(page, (ws, _query, turn) => {
      if (turn === 1) send(ws, { type: 'error', code: 'generation_failed', content: 'The tutor is unavailable right now.' });
      else send(ws, { type: 'content', content: 'Second try worked.' }, { type: 'done', message_id: 'e2e-answer' });
    });
    await openChat(page);
    await ask(page, 'What is a tree?');

    const chat = conversation(page);
    await expect(chat.getByRole('alert')).toContainText('The tutor is unavailable right now.');
    await chat.getByRole('button', { name: 'Try again' }).click();
    await expect(chat.getByText('Second try worked.')).toBeVisible();
    await expect(chat.getByRole('alert')).toBeHidden();
  });

  test('deleting a conversation asks first', async ({ page }) => {
    const deleted: string[] = [];
    await page.route(apiPath('/chat-sessions'), (route) => {
      if (route.request().method() !== 'GET') return route.fallback();
      return route.fulfill({ json: deleted.length ? [] : [
        { session_id: 'e2e-old', title: 'Old questions about stacks', message_count: 2, updated_at: '2026-01-15T10:00:00Z' },
      ] });
    });
    await page.route(apiPath('/chat-history'), (route) => {
      const old = new URL(route.request().url()).searchParams.get('session_id') === 'e2e-old';
      return old ? route.fulfill({ json: [] }) : route.fallback();
    });
    await page.route(apiPath('/chat-sessions/e2e-old'), (route) => {
      deleted.push(route.request().method());
      return route.fulfill({ json: { status: 'deleted' } });
    });
    await openChat(page);

    const open = page.getByRole('button', { name: 'Delete conversation Old questions about stacks' });
    const dialog = page.getByRole('dialog', { name: 'Delete conversation?' });
    await open.click();
    await expect(dialog).toContainText('Old questions about stacks');
    await dialog.getByRole('button', { name: 'Cancel' }).click();
    await expect(dialog).toBeHidden();
    expect(deleted).toEqual([]);

    await open.click();
    await dialog.getByRole('button', { name: 'Delete', exact: true }).click();
    await expect(dialog).toBeHidden();
    await expect(open).toBeHidden();
    await expect(page.getByRole('button', { name: 'Unsent conversation' })).toBeVisible();
    expect(deleted).toEqual(['DELETE']);
  });

  test('a question handed over by another page waits in the box', async ({ page }) => {
    const { code } = loadRun().courses[0];
    await page.goto(`/student/courses/${code}?ask=${encodeURIComponent('Help me revise: Heaps')}`);
    await expect(page.getByRole('textbox', { name: 'Ask a question' })).toHaveValue('Help me revise: Heaps', { timeout: 10000 });
    await expect(page).toHaveURL(`/student/courses/${code}`);
  });

  test('a starter question is sent when picked', async ({ page }) => {
    const sent = await mockTutor(page, ws => send(ws, { type: 'content', content: 'Here is an overview.' }, { type: 'done', message_id: 'e2e-answer' }));
    await openChat(page);
    await page.getByRole('button', { name: 'What are the main ideas in this course?' }).click();
    await expect(conversation(page).getByText('Here is an overview.')).toBeVisible();
    expect(sent[0].data?.question).toBe('What are the main ideas in this course?');
  });

  test('a course that does not exist says so', async ({ page }) => {
    await page.goto('/student/courses/E2E-NO-SUCH');
    await expect(page.getByRole('heading', { name: 'Course not found' })).toBeVisible({ timeout: 10000 });
    await page.getByRole('link', { name: 'See your courses' }).click();
    await expect(page).toHaveURL('/student/dashboard');
  });
});
