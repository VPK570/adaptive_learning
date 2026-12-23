import { deleteCourse, loadRun } from './support';

/** Accounts can't be deleted through the API, so they stay (e2e-*@test.edu). */
export default async function globalTeardown() {
  const { faculty, courses } = loadRun();
  for (const { code } of courses) await deleteCourse(faculty.token, code);
}
