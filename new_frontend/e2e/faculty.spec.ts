import { test, expect } from '@playwright/test';
import { apiPath, createCourse, curriculum, deleteCourse, loadRun, uniqueId } from './support';

test.describe('Faculty Dashboard', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/faculty/dashboard');
  });

  test('courses are listed with their numbers', async ({ page }) => {
    await expect(page.getByRole('heading', { name: 'Your courses' })).toBeVisible({ timeout: 10000 });
    const course = page.getByRole('listitem').filter({ has: page.getByRole('link', { name: loadRun().courses[0].name, exact: true }) });
    await expect(course).toContainText('1Students'); // global-setup enrolled a student
    await expect(course).toContainText('No notes yet');
  });

  test('add course button opens modal', async ({ page }) => {
    await page.getByRole('button', { name: 'Add course' }).click();
    await expect(page.getByRole('dialog', { name: 'Add course' })).toBeVisible();
  });

  test('a course can be added and opened', async ({ page }) => {
    const id = uniqueId().toUpperCase();
    const code = `E2C${id}`.slice(0, 20);
    await page.getByRole('button', { name: 'Add course' }).click();
    const dialog = page.getByRole('dialog', { name: 'Add course' });

    await dialog.getByRole('button', { name: 'Add course' }).click();
    await expect(dialog.getByText('Enter a course code.')).toBeVisible();
    await expect(dialog.getByText('Enter a course name.')).toBeVisible();
    await expect(dialog.getByText('Enter a short description.')).toBeVisible();

    await dialog.getByLabel('Course code').fill(code.toLowerCase());
    await dialog.getByLabel('Course name').fill(`E2E New Course ${id}`);
    await dialog.getByLabel('Description').fill('Created by the E2E tests.');
    try {
      await dialog.getByRole('button', { name: 'Add course' }).click();
      await expect(dialog).toBeHidden({ timeout: 10000 });
      await expect(page.getByText('Course added')).toBeVisible();
      await page.getByRole('link', { name: `E2E New Course ${id}`, exact: true }).click();
      await expect(page).toHaveURL(`/faculty/course/${code}`);
      await expect(page.getByText(/^Nothing yet\. Upload lecture notes/)).toBeVisible({ timeout: 10000 });
    } finally {
      await deleteCourse(loadRun().faculty.token, code);
    }
  });

  test('a course can be renamed and given an icon, and deleted by typing its code', async ({ page }) => {
    const id = uniqueId().toUpperCase();
    const course = { code: `E2D${id}`.slice(0, 20), name: `E2E Short-lived ${id}` };
    const { token } = loadRun().faculty;
    await createCourse(token, course);
    try {
      await page.reload();
      await page.getByRole('button', { name: `Edit ${course.name}` }).click();
      const edit = page.getByRole('dialog', { name: `Edit ${course.code}` });
      await edit.getByLabel('Course name').fill(`${course.name} again`);
      await expect(edit.getByRole('radio', { name: 'General' })).toBeChecked();
      await edit.getByRole('radio', { name: 'Physics' }).check({ force: true });
      await edit.getByRole('button', { name: 'Save' }).click();
      await expect(page.getByText('Course saved')).toBeVisible();
      await page.getByRole('button', { name: `Edit ${course.name} again` }).click();
      await expect(edit.getByRole('radio', { name: 'Physics' })).toBeChecked();
      await edit.getByRole('button', { name: 'Cancel' }).click();

      await page.getByRole('button', { name: `Delete ${course.name} again` }).click();
      const dialog = page.getByRole('dialog', { name: `Delete ${course.code}?` });
      const confirm = dialog.getByRole('button', { name: 'Delete course' });
      await expect(confirm).toBeDisabled();
      await dialog.getByRole('textbox').fill(course.code);
      await confirm.click();
      await expect(page.getByText(`${course.code} deleted`)).toBeVisible();
      await expect(page.getByRole('link', { name: `${course.name} again`, exact: true })).toBeHidden();
    } finally {
      await deleteCourse(token, course.code);
    }
  });

  test('sidebar nav has faculty items', async ({ page }) => {
    const nav = page.getByRole('navigation', { name: 'Primary' });
    for (const name of ['Courses', 'Question papers', 'Analytics']) {
      await expect(nav.getByRole('link', { name })).toBeVisible();
    }
  });
});

test.describe('Upload Materials', () => {
  const pdf = { name: 'lecture-1.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-1.4\n%%EOF\n') };

  test.beforeEach(async ({ page }) => {
    await page.goto(`/faculty/course/${loadRun().courses[0].code}`);
    await expect(page.getByText(/^Nothing yet\. Upload lecture notes/)).toBeVisible({ timeout: 10000 });
  });

  test('a PDF is uploaded and followed until it is processed', async ({ page }) => {
    let contentType = '';
    let polls = 0;
    await page.route(apiPath('/ingest'), async (route) => {
      expect(route.request().method()).toBe('POST');
      contentType = (await route.request().allHeaders())['content-type'];
      await route.fulfill({ json: { task_id: 'e2e-task', status: 'queued' } });
    });
    await page.route(apiPath('/tasks/e2e-task'), route => route.fulfill({ json: ++polls === 1
      ? { task_id: 'e2e-task', status: 'PROGRESS', result: null, error: null, progress: { stage: 'text', percent: 40, message: 'Embedding text' } }
      : { task_id: 'e2e-task', status: 'SUCCESS', result: { status: 'ingested' }, error: null, progress: null } }));

    await page.locator('input[type="file"]').setInputFiles(pdf);
    await expect(page.getByRole('heading', { name: 'Uploading' })).toBeVisible();
    await expect(page.getByText('Embedding text 40%')).toBeVisible({ timeout: 10000 });
    await expect(page.getByText('"lecture-1.pdf" uploaded and processed')).toBeVisible({ timeout: 10000 });
    await expect(page.getByRole('heading', { name: 'Uploading' })).toBeHidden();
    expect(contentType).toMatch(/^multipart\/form-data; boundary=/);
  });

  test('a failed upload can be retried', async ({ page }) => {
    let attempts = 0;
    await page.route(apiPath('/ingest'), route => (++attempts === 1
      ? route.fulfill({ status: 503, json: { detail: 'The upload queue is unavailable.' } })
      : route.fulfill({ json: { task_id: 'e2e-task', status: 'queued' } })));
    await page.route(apiPath('/tasks/e2e-task'), route => route.fulfill({
      json: { task_id: 'e2e-task', status: 'SUCCESS', result: { status: 'ingested' }, error: null, progress: null },
    }));

    await page.locator('input[type="file"]').setInputFiles(pdf);
    await expect(page.getByText('The upload queue is unavailable.', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Retry lecture-1.pdf' }).click();
    await expect(page.getByText('"lecture-1.pdf" uploaded and processed')).toBeVisible({ timeout: 10000 });
    expect(attempts).toBe(2);
  });

  test('several files each get their own topic before uploading', async ({ page }) => {
    const [course] = loadRun().courses;
    const bodies: string[] = [];
    await page.route(apiPath(`/courses/${course.code}/curriculum`), route => route.fulfill({ json: curriculum('Heaps', 'Tries') }));
    await page.route(apiPath('/ingest'), (route) => {
      bodies.push(route.request().postData() ?? '');
      return route.fulfill({ json: { task_id: `e2e-${bodies.length}`, status: 'queued' } });
    });
    await page.route(url => url.pathname.startsWith('/tasks/e2e-'), route => route.fulfill({
      json: { task_id: 'x', status: 'SUCCESS', result: { status: 'ingested' }, error: null, progress: null },
    }));
    await page.reload();
    await expect(page.getByRole('combobox', { name: 'Topic of the next upload' })).toBeVisible({ timeout: 10000 });
    await page.locator('input[type="file"]').setInputFiles([pdf, { ...pdf, name: 'lecture-2.pdf' }]);
    await expect(page.getByRole('heading', { name: 'Pick a topic for each file' })).toBeVisible();
    expect(bodies).toHaveLength(0);
    await page.getByRole('combobox', { name: 'lecture-2.pdf' }).click();
    await page.getByRole('option', { name: 'Tries' }).click();
    await page.getByRole('button', { name: 'Upload 2 files' }).click();
    await expect(page.getByText('2 files uploaded and processed')).toBeVisible({ timeout: 10000 });
    expect(bodies.filter(b => b.includes('course_topic:Tries'))).toHaveLength(1);
  });

  test('a file that is not a PDF is refused', async ({ page }) => {
    let uploads = 0;
    await page.route(apiPath('/ingest'), (route) => { uploads++; return route.abort(); });
    await page.locator('input[type="file"]').setInputFiles({ name: 'notes.txt', mimeType: 'text/plain', buffer: Buffer.from('hi') });
    await expect(page.getByText('"notes.txt" isn\'t a supported file type.')).toBeVisible();
    expect(uploads).toBe(0);
  });
});

test.describe('Generate Question Paper', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/faculty/generate');
  });

  test('config form renders', async ({ page }) => {
    for (const name of ['Question papers', 'What it covers', 'Sections', 'Difficulty']) {
      await expect(page.getByRole('heading', { name, exact: true })).toBeVisible({ timeout: 10000 });
    }
    await expect(page.getByRole('button', { name: 'Add section' })).toBeVisible();
  });

  test('bloom levels toggle', async ({ page }) => {
    const remember = page.getByRole('button', { name: 'Remember' });
    await expect(remember).toHaveAttribute('aria-pressed', 'true');
    await remember.click();
    await expect(remember).toHaveAttribute('aria-pressed', 'false');
  });

  test('the summary follows the sections', async ({ page }) => {
    const summary = page.getByRole('complementary', { name: 'Paper summary' });
    await expect(summary.getByText('100 marks')).toBeVisible({ timeout: 10000 });
    await page.getByRole('button', { name: 'Remove Section C' }).click();
    await expect(summary.getByText('50 marks')).toBeVisible();
    await expect(summary).toContainText('16 questions in 2 sections');
  });

  test('a paper needs a course, then can be read with its answers and edited', async ({ page }) => {
    const [course] = loadRun().courses;
    await page.route(apiPath('/generate-paper'), async (route) => {
      expect(route.request().postDataJSON()).toMatchObject({ course_code: course.code, total_marks: 100, duration_mins: 180 });
      await route.fulfill({ json: { ...paper('Cost of a heap push?'), ...summary } });
    });
    const paper = (question: string) => ({ course_code: course.code, total_marks: 100, duration_mins: 180, difficulty: 'Mixed', sections: [{
      name: 'Section A', question_type: 'mcq',
      questions: [{ question, marks: 2, taxonomy: 'Remember', options: ['Constant', 'Logarithmic'], answer: 'It is logarithmic.' }],
    }] });
    const summary = {
      paper_id: 'e2epaper', course_code: course.code, title: 'Whole course', total_marks: 100, duration_mins: 180, question_count: 1,
      created_at: '2026-01-15T10:00:00Z', updated_at: null,
    };
    await page.route(apiPath('/papers'), route => route.fulfill({ json: [summary] }));
    await page.route(apiPath('/papers/e2epaper'), route => route.fulfill({ json: { ...summary, paper: paper('Cost of a heap push?') } }));
    await page.route(apiPath('/papers/e2epaper/sections/0/questions/0'), (route) => {
      expect(route.request().postDataJSON()).toEqual({ question: 'Cost of a heap pop?' });
      return route.fulfill({ json: { ...summary, paper: paper('Cost of a heap pop?') } });
    });
    await page.getByRole('button', { name: 'Write paper' }).click();
    await expect(page.getByRole('complementary', { name: 'Paper summary' }).getByRole('alert')).toContainText('Pick a course.');
    await page.getByRole('radio', { name: course.name }).check({ force: true });
    await page.getByRole('button', { name: 'Write paper' }).click();
    await expect(page.getByText('Cost of a heap push?')).toBeVisible();
    await expect(page.getByText('It is logarithmic.')).toBeHidden();
    await page.getByRole('button', { name: 'Show answers' }).click();
    await expect(page.getByText('It is logarithmic.')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Download PDF' })).toBeEnabled();

    await page.getByRole('button', { name: 'Edit question 1 of Section A' }).click();
    await page.getByLabel('Question', { exact: true }).fill('Cost of a heap pop?');
    await page.getByRole('button', { name: 'Save' }).click();
    await expect(page.getByText('Question saved')).toBeVisible();
    await expect(page.getByText('Cost of a heap pop?')).toBeVisible();

    await page.reload(); // the paper is in the URL
    await expect(page.getByText('Cost of a heap push?')).toBeVisible({ timeout: 10000 });
    await page.getByRole('button', { name: 'Question papers' }).click();
    await expect(page.getByRole('button', { name: 'Open paper Whole course' })).toBeVisible();
  });
});
