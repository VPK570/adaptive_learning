"""Marking the written answers of a module test (#214).

- `test_mark`: one per written question of a script that was handed in. `status` is waiting, marked, or
  failed: marking didn't work and is tried again from `retry_at` on. `points` has per marking point of the
  question the `marks` given and the words of the answer they are for (`evidence`).
- `test_script.lease`: the worker that is marking it, until `leased_until`.
- `test_script.to_learn` counts what changed in the marks, `learned` how far the mastery model has followed.

Every statement is idempotent; `[*]` needs OVERWRITE, as in 0009. Do not edit once deployed.
"""

SQL = """
DEFINE TABLE IF NOT EXISTS test_mark SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id ON TABLE test_mark TYPE string;
DEFINE FIELD IF NOT EXISTS course_code ON TABLE test_mark TYPE string;
DEFINE FIELD IF NOT EXISTS test_id ON TABLE test_mark TYPE string;
DEFINE FIELD IF NOT EXISTS script_id ON TABLE test_mark TYPE string;
DEFINE FIELD IF NOT EXISTS question_id ON TABLE test_mark TYPE string;
DEFINE FIELD IF NOT EXISTS status ON TABLE test_mark TYPE string DEFAULT 'waiting' ASSERT $value IN ['waiting', 'marked', 'failed'];
DEFINE FIELD IF NOT EXISTS marks ON TABLE test_mark TYPE option<int>;
DEFINE FIELD IF NOT EXISTS points ON TABLE test_mark TYPE array<object> DEFAULT [];
DEFINE FIELD OVERWRITE points[*] ON TABLE test_mark TYPE object FLEXIBLE;
DEFINE FIELD IF NOT EXISTS marked_by ON TABLE test_mark TYPE option<string>;
DEFINE FIELD IF NOT EXISTS tries ON TABLE test_mark TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS retry_at ON TABLE test_mark TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS updated_at ON TABLE test_mark TYPE datetime VALUE time::now();
DEFINE INDEX IF NOT EXISTS test_mark_script_idx ON TABLE test_mark FIELDS script_id;
DEFINE INDEX IF NOT EXISTS test_mark_status_idx ON TABLE test_mark FIELDS status;
DEFINE INDEX IF NOT EXISTS test_mark_course_idx ON TABLE test_mark FIELDS course_code, user_id;

DEFINE FIELD IF NOT EXISTS lease ON TABLE test_script TYPE option<string>;
DEFINE FIELD IF NOT EXISTS leased_until ON TABLE test_script TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS to_learn ON TABLE test_script TYPE option<int>;
DEFINE FIELD IF NOT EXISTS learned ON TABLE test_script TYPE option<int>;

DEFINE EVENT IF NOT EXISTS test_script_cascade_delete_mark ON TABLE test_script WHEN $event = "DELETE" THEN {
    DELETE test_mark WHERE script_id = <string> $before.id;
};
DEFINE EVENT IF NOT EXISTS course_cascade_delete_test_mark ON TABLE course WHEN $event = "DELETE" THEN {
    DELETE test_mark WHERE course_code = $before.course_code;
};
"""
