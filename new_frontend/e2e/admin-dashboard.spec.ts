import { test, expect, type Locator, type Page } from '@playwright/test';
import { apiAs, createUser, loadRun, login, PASSWORD, uniqueId } from './support';

const openSection = (page: Page, name: string) =>
  page.getByRole('navigation', { name: 'Primary' }).getByRole('link', { name }).click();

/** Opens the row's menu and picks an action. */
const act = async (row: Locator, action: string) => {
  await row.getByRole('button', { name: /^Actions for/ }).click();
  await row.page().getByRole('menuitem', { name: action }).click();
};

const openUsers = async (page: Page) => {
  await openSection(page, 'People');
  await expect(page.getByRole('table', { name: 'Users' })).toBeVisible({ timeout: 10000 });
};

test.describe('Admin Dashboard', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/admin/dashboard');
  });

  test('page renders with title', async ({ page }) => {
    await expect(page.getByRole('heading', { name: 'Overview' })).toBeVisible({ timeout: 10000 });
    await expect(page.getByText('Who’s here and what they’re using.')).toBeVisible();
  });

  test('overview sums up the platform', async ({ page }) => {
    await expect(page.getByText(/^\d+ people share \d+ courses\. The tutor has read \d+ documents and held \d+ conversations\.$/)).toBeVisible({ timeout: 10000 });
  });

  test('overview lists the newest people', async ({ page }) => {
    const table = page.getByRole('table', { name: 'Newest people' });
    await expect(table).toBeVisible({ timeout: 10000 });
    await expect(table.getByText(/@/).first()).toBeVisible();
  });

  test('people opens from the sidebar', async ({ page }) => {
    await openUsers(page);
    await expect(page.getByRole('heading', { name: 'People', level: 1 })).toBeVisible();
    await expect(page.getByRole('table', { name: 'Newest people' })).toBeHidden();
  });

  test('courses lists every course with its owner', async ({ page }) => {
    const { courses: [course], faculty } = loadRun();
    await openSection(page, 'Courses');
    await page.getByLabel('Search courses').fill(course.code);
    await expect(page.getByLabel(`Owner of ${course.code}`)).toHaveValue(faculty.email, { timeout: 10000 });
  });

  test('a student can be added, enrolled and disabled', async ({ page }) => {
    const id = uniqueId();
    const email = `e2e-added-${id}@test.edu`;
    const name = `E2E Added ${id}`;
    const { courses: [course] } = loadRun();
    await openUsers(page);

    await page.getByRole('button', { name: 'Add person' }).click();
    const add = page.getByRole('dialog', { name: 'Add person' });
    await add.getByLabel('Email').fill(email);
    await add.getByLabel('Name (optional)').fill(name);
    await add.getByLabel('Role').selectOption('student');
    await add.getByLabel('Initial password').fill('short');
    await expect(add.getByText('Use at least 8 characters.')).toBeVisible();
    await add.getByLabel('Initial password').fill(PASSWORD);
    await add.locator('button[type="submit"]').click();
    await expect(add).toBeHidden({ timeout: 10000 });

    await page.getByLabel('Search users').fill(email);
    const row = page.getByRole('row').filter({ hasText: email });
    await expect(row.getByText('Active', { exact: true })).toBeVisible({ timeout: 10000 });
    expect((await login(email, PASSWORD)).role).toBe('student');

    await act(row, 'Assign courses');
    const assign = page.getByRole('dialog', { name: `Assign courses to ${name}` });
    await assign.getByRole('checkbox', { name: course.name }).check();
    await assign.getByRole('button', { name: 'Save' }).click();
    await expect(page.getByText('Courses saved')).toBeVisible();
    await expect(assign).toBeHidden();
    await act(row, 'Assign courses');
    await expect(assign.getByRole('checkbox', { name: course.name })).toBeChecked();
    await assign.getByRole('button', { name: 'Cancel' }).click();

    await act(row, 'Disable account');
    await page.getByRole('dialog').getByRole('button', { name: /disable/i }).click();
    await expect(row.getByText('Disabled', { exact: true })).toBeVisible({ timeout: 10000 });
    await expect(login(email, PASSWORD)).rejects.toThrow('Account is disabled');
  });

  test('a list of students can be enrolled, and an account deleted', async ({ page }) => {
    const { admin, courses: [, course] } = loadRun();
    const user = await createUser(admin.token, 'student');
    await page.goto('/admin/dashboard?tab=courses');
    await page.getByRole('button', { name: `Enrol students in ${course.code}` }).click();
    const dialog = page.getByRole('dialog', { name: 'Enrol students' });
    await dialog.getByLabel('Student emails').fill(`${user.email}, nobody-${user.email}`);
    await dialog.getByRole('button', { name: 'Preview' }).click();
    await expect(dialog.getByText('Will be enrolled (1)')).toBeVisible();
    await expect(dialog.getByText('No account (1)')).toBeVisible();
    await dialog.getByRole('button', { name: 'Enrol 1 student' }).click();
    await expect(dialog.getByText(/^Enrolled 1 student in/)).toBeVisible();
    await dialog.getByRole('button', { name: 'Done' }).click();

    await page.getByRole('button', { name: `Students in ${course.code}`, exact: true }).click();
    const list = page.getByRole('dialog', { name: `Students in ${course.code}` });
    await expect(list.getByRole('row').filter({ hasText: user.email })).toBeVisible();
    await list.getByRole('button', { name: 'Close' }).last().click();

    await page.goto('/admin/dashboard?tab=users');
    await page.getByLabel('Search users').fill(user.email);
    await act(page.getByRole('row').filter({ hasText: user.email }), 'Delete account');
    await page.getByRole('dialog', { name: `Delete ${user.name}?` }).getByRole('button', { name: 'Delete account' }).click();
    await expect(page.getByText(`${user.name} deleted`)).toBeVisible();
    await expect(page.getByText('No one matches those filters.')).toBeVisible();
  });

  test('admins cannot disable or demote themselves', async ({ page }) => {
    await openUsers(page);
    await page.getByLabel('Search users').fill(loadRun().admin.email);
    const row = page.getByRole('row').filter({ hasText: loadRun().admin.email });
    await expect(row.getByText('You', { exact: true })).toBeVisible({ timeout: 10000 });
    await expect(row.getByRole('button')).toHaveCount(0);
  });

  test('the row menu works from the keyboard', async ({ page }) => {
    const { faculty } = loadRun();
    await openUsers(page);
    await page.getByLabel('Search users').fill(faculty.email);
    const button = page.getByRole('button', { name: `Actions for ${faculty.name}` });
    await button.press('Enter');
    await expect(page.getByRole('menuitem', { name: 'Change role' })).toBeFocused();
    await page.keyboard.press('ArrowDown');
    await expect(page.getByRole('menuitem', { name: 'Reset password' })).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('menu')).toBeHidden();
    await expect(button).toBeFocused();
  });

  test('signing a user out ends their sessions', async ({ page }) => {
    const user = await createUser(loadRun().admin.token, 'student');
    const device = await apiAs((await login(user.email, PASSWORD)).token);
    expect((await device.get('/users/me')).status()).toBe(200);

    await openUsers(page);
    await page.getByLabel('Search users').fill(user.email);
    await act(page.getByRole('row').filter({ hasText: user.email }), 'Sign out everywhere');
    const dialog = page.getByRole('dialog', { name: `Sign ${user.name} out everywhere?` });
    await dialog.getByRole('button', { name: 'Sign out everywhere' }).click();
    await expect(page.getByText(`${user.name} was signed out everywhere`)).toBeVisible();
    await expect(dialog).toBeHidden();

    expect((await device.get('/users/me')).status()).toBe(401);
    await device.dispose();
  });

  test('a locked-out account can be unlocked', async ({ page }) => {
    const { email } = await createUser(loadRun().admin.token, 'student');
    const attempt = (password: string) => login(email, password).then(() => 'ok', (e: Error) => e.message);
    let last = '';
    for (let i = 0; i < 50 && !last.includes('429'); i++) last = await attempt('wrong password');
    expect(last).toContain('429');
    expect(await attempt(PASSWORD)).toContain('429'); // even the right password has to wait

    await openSection(page, 'Lockouts');
    await expect(page.getByRole('heading', { name: 'Lockouts' })).toBeVisible();
    const row = page.getByRole('table', { name: 'Accounts with failed sign-ins' }).getByRole('row').filter({ hasText: email });
    await expect(row.getByText(/^Locked for about \d+ minutes?$/)).toBeVisible({ timeout: 10000 });
    await row.getByRole('button', { name: `Unlock ${email}` }).click();
    await expect(page.getByText(`Cleared failed sign-ins for ${email}`)).toBeVisible();
    await expect(row).toBeHidden();
    expect(await attempt(PASSWORD)).toBe('ok');
  });

  test('users can be imported from a CSV, all or none', async ({ page }) => {
    const id = uniqueId();
    const [first, second] = [`e2e-csv-a-${id}@test.edu`, `e2e-csv-b-${id}@test.edu`];
    const csv = (...rows: string[]) => ({
      name: 'users.csv', mimeType: 'text/csv', buffer: Buffer.from(['email,password,name,role', ...rows].join('\r\n')),
    });
    await openUsers(page);
    await page.getByRole('button', { name: 'Import CSV' }).click();
    const dialog = page.getByRole('dialog', { name: 'Import people from CSV' });
    const submit = dialog.getByRole('button', { name: 'Import people' });
    await expect(submit).toBeDisabled();

    await dialog.getByLabel('CSV file').setInputFiles(csv(`${first},${PASSWORD},E2E A,`, `${second},short,E2E B,faculty`));
    await submit.click();
    await expect(dialog.getByText('1 row needs fixing. No accounts were created.')).toBeVisible({ timeout: 10000 });
    const badRows = dialog.getByRole('list', { name: 'Rows to fix' }).getByRole('listitem');
    await expect(badRows).toHaveCount(1);
    await expect(badRows).toContainText(`Line 3 (${second})`);
    await expect(login(first, PASSWORD)).rejects.toThrow('401'); // the good row was not created either

    await dialog.getByLabel('CSV file').setInputFiles(csv(`${first},${PASSWORD},E2E A,`, `${second},${PASSWORD},E2E B,faculty`));
    await submit.click();
    await expect(page.getByText('Added 2 people')).toBeVisible({ timeout: 10000 });
    await expect(dialog).toBeHidden();
    expect((await login(first, PASSWORD)).role).toBe('student');
    expect((await login(second, PASSWORD)).role).toBe('faculty');
  });
});
