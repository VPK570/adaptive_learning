import { test, expect } from '@playwright/test';
import { apiAs, createUser, loadRun, login, PASSWORD, signIn, uniqueId } from './support';

test.describe('Authentication', () => {

  test('login page renders with all elements', async ({ page }) => {
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible();
    await expect(page.getByText('Vbook LM')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Sign in' })).toBeVisible();
    await expect(page.locator('#email')).toBeVisible();
    await expect(page.locator('#password')).toBeVisible();
  });

  test('pages carry a Content-Security-Policy that the app itself respects', async ({ page }) => {
    const violations: string[] = [];
    page.on('console', m => { if (/content security policy/i.test(m.text())) violations.push(m.text()); });
    const res = await page.goto('/');
    expect(res?.headers()['content-security-policy']).toContain("default-src 'self'");
    await expect(page.getByRole('button', { name: 'Sign in' })).toBeVisible();
    expect(violations).toEqual([]);
  });

  test('password can be shown and hidden', async ({ page }) => {
    await page.goto('/');
    const password = page.locator('#password');
    await password.fill('secret');
    await expect(password).toHaveAttribute('type', 'password');
    await page.getByRole('button', { name: 'Show password' }).click();
    await expect(password).toHaveAttribute('type', 'text');
    await page.getByRole('button', { name: 'Hide password' }).click();
    await expect(password).toHaveAttribute('type', 'password');
  });

  test('empty email shows validation error', async ({ page }) => {
    await page.goto('/');
    await page.getByRole('button', { name: 'Sign in' }).click();
    await expect(page.getByText('Enter your email address.')).toBeVisible();
  });

  test('invalid email format shows validation error', async ({ page }) => {
    await page.goto('/');
    await page.locator('#email').fill('notanemail');
    await page.getByRole('button', { name: 'Sign in' }).click();
    await expect(page.getByText('Enter a full email address, like name@university.edu.')).toBeVisible();
  });

  test('empty password shows validation error', async ({ page }) => {
    await page.goto('/');
    await page.locator('#email').fill('test@test.edu');
    await page.getByRole('button', { name: 'Sign in' }).click();
    await expect(page.getByText('Enter your password.')).toBeVisible();
  });

  test('wrong credentials show server error', async ({ page }) => {
    await page.goto('/');
    // A new address each run: repeated failures for one address lock it out.
    await signIn(page, `nobody-${uniqueId()}@test.edu`, 'wrongpass');
    await expect(page.getByText('Incorrect email or password')).toBeVisible({ timeout: 10000 });
    await expect(page).toHaveURL('/');
  });

  for (const role of ['student', 'faculty', 'admin'] as const) {
    test(`${role} login lands on the ${role} dashboard`, async ({ page }) => {
      const user = await createUser(loadRun().admin.token, role);
      await page.goto('/');
      await signIn(page, user.email, PASSWORD);
      await expect(page).toHaveURL(`/${role}/dashboard`, { timeout: 10000 });
      await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
    });
  }

  test('successful student login and logout', async ({ page }) => {
    await page.goto('/');
    await signIn(page, loadRun().student.email, PASSWORD);
    await expect(page).toHaveURL(/\/student\/dashboard/, { timeout: 10000 });
    await expect(page.getByText(/welcome back/i)).toBeVisible();

    await page.getByRole('button', { name: 'Sign out' }).click();
    await expect(page).toHaveURL('/');
    await expect(page.getByRole('button', { name: 'Sign in' })).toBeVisible();

    await page.goto('/student/dashboard');
    await expect(page).toHaveURL(/\/\?redirect=/);
  });

  test('login returns to the page that asked for it', async ({ page }) => {
    await page.goto('/student/progress');
    await expect(page).toHaveURL('/?redirect=%2Fstudent%2Fprogress');
    await signIn(page, loadRun().student.email, PASSWORD);
    await expect(page).toHaveURL('/student/progress', { timeout: 10000 });
  });

  for (const target of ['https://example.com/', '//example.com/', '/\\example.com/']) {
    test(`login ignores a redirect to another site: ${target}`, async ({ page }) => {
      await page.goto(`/?redirect=${encodeURIComponent(target)}`);
      await signIn(page, loadRun().student.email, PASSWORD);
      await expect(page).toHaveURL('/student/dashboard', { timeout: 10000 });
    });
  }

  test('expired session goes to login with a notice, then back', async ({ page }) => {
    const { email } = loadRun().student;
    await page.goto('/');
    await page.evaluate((user) => {
      window.localStorage.setItem('uniauth', JSON.stringify({
        state: { token: 'not-a-valid-token', user, isAuthenticated: true }, version: 0,
      }));
    }, { email, role: 'student', name: 'E2E' });

    await page.goto('/student/progress');
    await expect(page).toHaveURL('/?expired=1&redirect=%2Fstudent%2Fprogress', { timeout: 10000 });
    await expect(page.getByText(/^You were signed out after a while/)).toBeVisible();

    await signIn(page, email, PASSWORD);
    await expect(page).toHaveURL('/student/progress', { timeout: 10000 });
  });

  test('changing the password keeps this session and ends the others', async ({ page }) => {
    const user = await createUser(loadRun().admin.token, 'student');
    const other = await login(user.email, PASSWORD);
    const newPassword = `${PASSWORD}-new`;

    await page.goto('/?redirect=%2Fstudent%2Fprofile');
    await signIn(page, user.email, PASSWORD);
    const form = page.getByRole('form', { name: 'Change password' });
    await expect(form).toBeVisible({ timeout: 10000 });
    const fill = async (current: string, next: string, confirm: string) => {
      await form.getByLabel('Current password').fill(current);
      await form.getByLabel('New password', { exact: true }).fill(next);
      await form.getByLabel('Confirm new password').fill(confirm);
      await form.getByRole('button', { name: 'Change password' }).click();
    };

    await fill(PASSWORD, newPassword, 'something else');
    await expect(form.getByText('Passwords don’t match.')).toBeVisible();

    await fill('not my password', newPassword, newPassword);
    await expect(page.getByText('Current password is incorrect')).toBeVisible();

    // Tokens are dated to the second, and one from the same second as the change stays valid.
    await page.waitForTimeout(1100);
    await fill(PASSWORD, newPassword, newPassword);
    await expect(page.getByText('Password changed. Other devices have been signed out.')).toBeVisible();

    await page.reload();
    await expect(form).toBeVisible({ timeout: 10000 });
    const otherDevice = await apiAs(other.token);
    expect((await otherDevice.get('/users/me')).status()).toBe(401);
    await otherDevice.dispose();
    await expect(login(user.email, PASSWORD)).rejects.toThrow('401');
    await login(user.email, newPassword);
  });
});
