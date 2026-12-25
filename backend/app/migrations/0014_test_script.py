"""What a student hands in for a module test (#213).

`test_script`: one per student and test. `answers` maps the id of a question to its answer: `text` or
`choice`, `flagged`, `rev` (counts the changes), `writer` and `seq` (which browser tab wrote it, and its how
manieth save it was) and `spent` (tab -> milliseconds). `rev` counts the changes of the whole script.
`status` goes from open to marking to marked.

Every statement is idempotent. Do not edit once deployed.
"""

SQL = """
DEFINE TABLE IF NOT EXISTS test_script SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id ON TABLE test_script TYPE string;
DEFINE FIELD IF NOT EXISTS course_code ON TABLE test_script TYPE string;
DEFINE FIELD IF NOT EXISTS module_no ON TABLE test_script TYPE int;
DEFINE FIELD IF NOT EXISTS test_id ON TABLE test_script TYPE string;
DEFINE FIELD IF NOT EXISTS status ON TABLE test_script TYPE string DEFAULT 'open' ASSERT $value IN ['open', 'marking', 'marked'];
DEFINE FIELD IF NOT EXISTS answers ON TABLE test_script TYPE object FLEXIBLE DEFAULT {};
DEFINE FIELD IF NOT EXISTS rev ON TABLE test_script TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS started_at ON TABLE test_script TYPE datetime DEFAULT time::now() READONLY;
DEFINE FIELD IF NOT EXISTS submitted_at ON TABLE test_script TYPE option<datetime>;
DEFINE INDEX IF NOT EXISTS test_script_uniq ON TABLE test_script FIELDS user_id, test_id UNIQUE;
DEFINE INDEX IF NOT EXISTS test_script_test_idx ON TABLE test_script FIELDS test_id;
DEFINE INDEX IF NOT EXISTS test_script_course_idx ON TABLE test_script FIELDS course_code;

DEFINE EVENT IF NOT EXISTS module_test_cascade_delete_script ON TABLE module_test WHEN $event = "DELETE" THEN {
    DELETE test_script WHERE test_id = <string> $before.id;
};
DEFINE EVENT IF NOT EXISTS course_cascade_delete_test_script ON TABLE course WHEN $event = "DELETE" THEN {
    DELETE test_script WHERE course_code = $before.course_code;
};
"""
