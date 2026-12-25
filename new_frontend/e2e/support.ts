import fs from 'fs';
import path from 'path';
import { request, type APIRequestContext, type Page } from '@playwright/test';

/** Where the frontend runs. API calls go through its proxy, so this is the only address needed. */
export const BASE_URL = (process.env.E2E_BASE_URL || 'http://localhost:3000').replace(/\/+$/, '');

/** An existing admin account; the default is the one a development backend creates at startup. */
const ADMIN_EMAIL = process.env.E2E_ADMIN_EMAIL || 'admin@test.com';
const ADMIN_PASSWORD = process.env.E2E_ADMIN_PASSWORD || 'password123';

export const PASSWORD = 'e2e-testpass-123';

const AUTH_DIR = path.resolve(__dirname, '../.auth');
const RUN_FILE = path.join(AUTH_DIR, 'run.json');
export const authFile = (role: Role) => path.join(AUTH_DIR, `${role}.json`);

export type Role = 'student' | 'faculty' | 'admin';
export interface Account { email: string; name: string; role: Role; token: string }
export interface E2ECourse { code: string; name: string }
export interface Run {
  student: Account;
  faculty: Account;
  admin: Account;
  /** Owned by the faculty account; the student is enrolled in both. */
  courses: [E2ECourse, E2ECourse];
}

/** Accounts and courses made by global-setup for this run. */
export const loadRun = (): Run => JSON.parse(fs.readFileSync(RUN_FILE, 'utf8'));

export function saveRun(run: Run) {
  fs.mkdirSync(AUTH_DIR, { recursive: true });
  fs.writeFileSync(RUN_FILE, JSON.stringify(run), { mode: 0o600 });
  for (const role of ['student', 'faculty', 'admin'] as const) {
    const { email, name, token } = run[role];
    const session = { state: { token, user: { email, role, name }, isAuthenticated: true }, version: 0 };
    fs.writeFileSync(authFile(role), JSON.stringify({
      cookies: [],
      origins: [{
        origin: new URL(BASE_URL).origin,
        localStorage: [{ name: 'uniauth', value: JSON.stringify(session) }],
      }],
    }), { mode: 0o600 });
  }
}

let counter = 0;
/** Unique per call, letters and digits only. */
export const uniqueId = () => `${Date.now().toString(36)}${process.pid.toString(36)}${counter++}`;

export const apiAs = (token?: string): Promise<APIRequestContext> => request.newContext({
  baseURL: BASE_URL,
  extraHTTPHeaders: token ? { Authorization: `Bearer ${token}` } : {},
});

async function json(res: Awaited<ReturnType<APIRequestContext['get']>>, what: string): Promise<any> {
  if (!res.ok()) throw new Error(`${what} failed: ${res.status()} ${await res.text()}`);
  return res.json();
}

export async function login(email: string, password: string): Promise<Account> {
  const api = await apiAs();
  try {
    const body = await json(
      await api.post('/auth/login', { form: { username: email, password } }),
      `Sign-in as ${email} at ${BASE_URL}`,
    );
    return { email, role: body.role, name: body.name || email.split('@')[0], token: body.access_token };
  } finally {
    await api.dispose();
  }
}

export const loginAdmin = () => login(ADMIN_EMAIL, ADMIN_PASSWORD);

/** Accounts are made by the admin: self-registration may be off and only ever makes students. */
export async function createUser(adminToken: string, role: Role) {
  const id = uniqueId();
  const user = { email: `e2e-${role}-${id}@test.edu`, name: `E2E ${role} ${id}`, role };
  const api = await apiAs(adminToken);
  try {
    const { id: userId } = await json(
      await api.post('/admin/users', { data: { ...user, password: PASSWORD } }), `Creating ${user.email}`);
    return { ...user, id: userId as string };
  } finally {
    await api.dispose();
  }
}

export async function createCourse(facultyToken: string, course: E2ECourse) {
  const api = await apiAs(facultyToken);
  try {
    await json(await api.post('/courses', {
      data: { course_code: course.code, course_name: course.name, description: 'Created by the E2E tests.' },
    }), `Creating course ${course.code}`);
  } finally {
    await api.dispose();
  }
}

export async function enrol(adminToken: string, userId: string, codes: string[]) {
  const api = await apiAs(adminToken);
  try {
    await json(await api.put(`/admin/users/${userId}/courses`, { data: { course_codes: codes } }), 'Enrolling');
  } finally {
    await api.dispose();
  }
}

export async function deleteCourse(facultyToken: string, code: string) {
  const api = await apiAs(facultyToken);
  try {
    const res = await api.delete(`/courses/${code}`);
    if (!res.ok() && res.status() !== 404) console.warn(`Could not delete course ${code}: ${res.status()}`);
  } finally {
    await api.dispose();
  }
}

/** Fills in and submits the login form that is on screen. */
export async function signIn(page: Page, email: string, password: string) {
  await page.getByLabel('University email').fill(email);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Sign in' }).click();
}

/**
 * Matches an API path exactly, for page.route(). A glob such as `**\/quiz` would also catch the
 * page /student/quiz.
 */
export const apiPath = (pathname: string) => (url: URL) => url.pathname === pathname;

/**
 * Picks a course and types a topic before the router's transition can finish. Everything runs in
 * one browser task (React renders the clicks and keys in between), so the order never varies.
 */
export const pickCourseAndTypeTopic = (page: Page, course: string, topicSelector: string, topic: string) =>
  page.evaluate(async ({ course, topicSelector, topic }) => {
    const rendered = async () => { for (let i = 0; i < 5; i++) await Promise.resolve(); };
    const set = (el: Element, value: string) =>
      Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value')!.set!.call(el, value);
    document.querySelector<HTMLElement>(`input[type="radio"][value="${course}"]`)!.click();
    await rendered();
    const box = document.querySelector<HTMLInputElement>(topicSelector)!;
    set(box, topic);
    box.dispatchEvent(new Event('input', { bubbles: true }));
    await rendered();
    box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true }));
    await rendered();
  }, { course, topicSelector, topic });

/** An approved curriculum with one module, as GET /courses/{code}/curriculum returns it. Topic ids are `course_topic:<name>`. */
export const curriculum = (...topics: string[]) => ({
  has_curriculum: true,
  outcomes: [],
  modules: [{
    module_no: 1, title: 'Basics', hours: null,
    topics: topics.map((topic_name, order_index) => ({
      id: `course_topic:${topic_name}`, topic_name, order_index, module_no: 1, subtopics: [], prerequisites: [], learning_objectives: [],
    })),
  }],
});

/** A small real PDF, one page per item: its lines of text, or no text at all, like a scan. */
export function makePdf(pages: string[][]): Buffer {
  const objects = ['<< /Type /Catalog /Pages 2 0 R >>', '', '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>'];
  const kids = pages.map(lines => {
    const content = lines.length
      ? `BT /F1 18 Tf 72 700 Td 26 TL ${lines.map(l => `(${l.replace(/[\\()]/g, '\\$&')}) Tj T*`).join(' ')} ET`
      : '0.8 g 72 300 400 300 re f';
    objects.push(`<< /Length ${content.length} >>\nstream\n${content}\nendstream`);
    objects.push(`<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents ${objects.length} 0 R >>`);
    return `${objects.length} 0 R`;
  });
  objects[1] = `<< /Type /Pages /Kids [${kids.join(' ')}] /Count ${kids.length} >>`;
  let out = '%PDF-1.4\n';
  const offsets = objects.map((body, i) => {
    const at = out.length;
    out += `${i + 1} 0 obj\n${body}\nendobj\n`;
    return at;
  });
  const xref = out.length;
  out += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n${offsets.map(o => `${String(o).padStart(10, '0')} 00000 n \n`).join('')}`;
  out += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  return Buffer.from(out, 'latin1');
}

const SHOTS = process.env.E2E_SHOTS;
/** For looking at the screens by hand: E2E_SHOTS=folder. */
export async function shots(page: Page, name: string) {
  if (!SHOTS) return;
  for (const theme of ['light', 'dark']) {
    await page.evaluate(dark => document.documentElement.classList.toggle('dark', dark), theme === 'dark');
    for (const width of [360, 1280]) {
      await page.setViewportSize({ width, height: 900 });
      // A full-page picture of a scrolled page shows what is fixed above the window, such as the skip link.
      await page.evaluate(() => window.scrollTo(0, 0));
      await page.waitForTimeout(400);
      await page.screenshot({ path: `${SHOTS}/${name}-${width}-${theme}.png`, fullPage: true });
    }
  }
  await page.evaluate(() => document.documentElement.classList.remove('dark'));
}
