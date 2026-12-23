"""Session revocation on password change, quiz retake provenance, and indexes for hot per-user lookups.

- `user.password_changed_at`: set whenever a password is changed (self-service or by an
  admin). Tokens issued before it are rejected by the auth middleware, so changing a
  password signs out every other session. `option<...>`, so existing rows stay valid.
- `quiz.retake_of`: retakes now start from a server-side draft (answers lock on first
  submission, like first attempts), so `draft_id` no longer tells first attempts apart;
  this does. Rows saved before keep NONE, and their retakes carry a `quiz:` draft_id.
- `chat_message (user_id, course_code)`: the chat sidebar lists a student's sessions for a
  course on every page load; the existing (course_code, session_id) index doesn't cover it.
- `flashcard_set (user_id, course_code)`: the saved-decks list.
- `enrollment (course_code)`: per-course student counts and rosters; the unique
  (student_id, course_code) index only serves lookups that start with the student.

Every statement is idempotent, like the baseline. Do not edit once deployed.
"""

SQL = """
DEFINE FIELD IF NOT EXISTS password_changed_at ON TABLE user TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS retake_of ON TABLE quiz TYPE option<string>;

DEFINE INDEX IF NOT EXISTS chat_user_course_idx ON TABLE chat_message FIELDS user_id, course_code;
DEFINE INDEX IF NOT EXISTS flashcard_user_course_idx ON TABLE flashcard_set FIELDS user_id, course_code;
DEFINE INDEX IF NOT EXISTS enrollment_course_idx ON TABLE enrollment FIELDS course_code;
"""
