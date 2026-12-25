"""Faculty change marks of a module test, and students ask for it (#217, #218).

On `test_mark`: `recheck` is open or answered, `recheck_reason` and `recheck_at` are the student's one request
per question. `changes` has every decision of faculty, oldest first: `before` and `after` with the marks and
points, `by`, `at` and an optional `note`. The marks before the first change are the original ones.

Every statement is idempotent; `[*]` needs OVERWRITE, as in 0009. Do not edit once deployed.
"""

SQL = """
DEFINE FIELD IF NOT EXISTS recheck ON TABLE test_mark TYPE option<string> ASSERT $value = NONE OR $value IN ['open', 'answered'];
DEFINE FIELD IF NOT EXISTS recheck_reason ON TABLE test_mark TYPE option<string>;
DEFINE FIELD IF NOT EXISTS recheck_at ON TABLE test_mark TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS changes ON TABLE test_mark TYPE option<array<object>>;
DEFINE FIELD OVERWRITE changes[*] ON TABLE test_mark TYPE object FLEXIBLE;
DEFINE INDEX IF NOT EXISTS test_mark_test_idx ON TABLE test_mark FIELDS test_id;
"""
