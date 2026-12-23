import { createCourse, createUser, enrol, login, loginAdmin, PASSWORD, saveRun, uniqueId, type E2ECourse } from './support';

/** A fresh student and faculty account per run, so specs can rely on an empty history. */
async function globalSetup() {
  const admin = await loginAdmin();
  if (admin.role !== 'admin') throw new Error(`${admin.email} is not an admin`);

  const [student, faculty] = [await createUser(admin.token, 'student'), await createUser(admin.token, 'faculty')];
  const facultySession = await login(faculty.email, PASSWORD);

  const id = uniqueId().toUpperCase();
  const courses: [E2ECourse, E2ECourse] = [
    { code: `E2A${id}`.slice(0, 20), name: `E2E Algorithms ${id}` },
    { code: `E2B${id}`.slice(0, 20), name: `E2E Mathematics ${id}` },
  ];
  for (const course of courses) await createCourse(facultySession.token, course);
  await enrol(admin.token, student.id, courses.map(c => c.code));

  saveRun({ student: await login(student.email, PASSWORD), faculty: facultySession, admin, courses });
}

export default globalSetup;
