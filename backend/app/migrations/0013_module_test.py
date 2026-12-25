"""The test at the end of a module (#212).

- `module_test`: one per course and module, the same for every student. `status` and `run` are as in
  `unit_content`: how far making it is, and which request it belongs to. `basis` is a hash of the units it
  was made from. `questions` holds the paper with its model answers and marking points; `rev` counts the
  changes. Students see it from `published_at` on. `locked_at` is when the first student started: from then
  on only corrections are possible (see `module_test.py`).

Every statement is idempotent; `[*]` needs OVERWRITE, as in 0009. Do not edit once deployed.
"""

SQL = """
DEFINE TABLE IF NOT EXISTS module_test SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS course_code ON TABLE module_test TYPE string;
DEFINE FIELD IF NOT EXISTS module_no ON TABLE module_test TYPE int;
DEFINE FIELD IF NOT EXISTS status ON TABLE module_test TYPE string ASSERT $value IN ['making', 'ready', 'failed'];
DEFINE FIELD IF NOT EXISTS run ON TABLE module_test TYPE string;
DEFINE FIELD IF NOT EXISTS error ON TABLE module_test TYPE option<string>;
DEFINE FIELD IF NOT EXISTS basis ON TABLE module_test TYPE option<string>;
DEFINE FIELD IF NOT EXISTS questions ON TABLE module_test TYPE array<object> DEFAULT [];
DEFINE FIELD OVERWRITE questions[*] ON TABLE module_test TYPE object FLEXIBLE;
DEFINE FIELD IF NOT EXISTS rev ON TABLE module_test TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS published_at ON TABLE module_test TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS locked_at ON TABLE module_test TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS updated_at ON TABLE module_test TYPE datetime VALUE time::now();
DEFINE INDEX IF NOT EXISTS module_test_uniq ON TABLE module_test FIELDS course_code, module_no UNIQUE;

DEFINE EVENT IF NOT EXISTS course_cascade_delete_module_test ON TABLE course WHEN $event = "DELETE" THEN {
    DELETE module_test WHERE course_code = $before.course_code;
};
"""
