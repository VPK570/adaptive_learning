import { test, expect } from '@playwright/test';
import { authFile, type Role } from './support';

test.describe('Auth Guards', () => {
  for (const path of ['/student/dashboard', '/faculty/dashboard', '/admin/dashboard']) {
    test(`unauthenticated user redirected from ${path}`, async ({ page }) => {
      await page.goto(path);
      await expect(page).toHaveURL(`/?redirect=${encodeURIComponent(path)}`, { timeout: 10000 });
      await expect(page.getByRole('button', { name: 'Sign in' })).toBeVisible();
    });
  }

  const wrongRole: [Role, string, string][] = [
    ['admin', '/student/dashboard', 'Welcome back'],
    ['student', '/admin/dashboard', 'Newest people'],
    ['student', '/faculty/dashboard', 'Add course'],
    ['faculty', '/admin/dashboard', 'Newest people'],
  ];
  for (const [role, path, content] of wrongRole) {
    test(`${role} opening ${path} is sent to their own dashboard`, async ({ browser }) => {
      const context = await browser.newContext({ storageState: authFile(role) });
      const page = await context.newPage();
      await page.goto(path);
      await expect(page).toHaveURL(`/${role}/dashboard`, { timeout: 10000 });
      await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
      await expect(page.locator('body')).not.toContainText(content);
      await context.close();
    });
  }
});
