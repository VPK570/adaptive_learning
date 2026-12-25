"""Revision (#219) and the notes to go with it (#220).

What a student got wrong isn't stored here: that is worked out from their saved cards, quizzes and test script.

- `revision_run`: the round of practice a student is in, one per module. `round` counts them. `items` are the
  questions in it by `refs` (see `revision.py`), each with what the student has answered so far.
- `revision_answer`: every answer given in such a round, kept when the next round begins.
- `revision_notes`: one per student and module. `status` and `run` as in `unit_content`; `notes` stays there
  while an update is being made. `covered` says which mistakes they are about: ref -> how often it was missed.

Every statement is idempotent; `[*]` needs OVERWRITE, as in 0009. Do not edit once deployed.
"""

SQL = """
DEFINE TABLE IF NOT EXISTS revision_run SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id ON TABLE revision_run TYPE string;
DEFINE FIELD IF NOT EXISTS course_code ON TABLE revision_run TYPE string;
DEFINE FIELD IF NOT EXISTS module_no ON TABLE revision_run TYPE int;
DEFINE FIELD IF NOT EXISTS round ON TABLE revision_run TYPE int;
DEFINE FIELD IF NOT EXISTS items ON TABLE revision_run TYPE array<object>;
DEFINE FIELD OVERWRITE items[*] ON TABLE revision_run TYPE object FLEXIBLE;
DEFINE FIELD IF NOT EXISTS rev ON TABLE revision_run TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS updated_at ON TABLE revision_run TYPE datetime VALUE time::now();
DEFINE INDEX IF NOT EXISTS revision_run_uniq ON TABLE revision_run FIELDS user_id, course_code, module_no UNIQUE;
DEFINE INDEX IF NOT EXISTS revision_run_course_idx ON TABLE revision_run FIELDS course_code;

DEFINE TABLE IF NOT EXISTS revision_answer SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id ON TABLE revision_answer TYPE string;
DEFINE FIELD IF NOT EXISTS course_code ON TABLE revision_answer TYPE string;
DEFINE FIELD IF NOT EXISTS module_no ON TABLE revision_answer TYPE int;
DEFINE FIELD IF NOT EXISTS refs ON TABLE revision_answer TYPE array<string>;
DEFINE FIELD IF NOT EXISTS why ON TABLE revision_answer TYPE string;
DEFINE FIELD IF NOT EXISTS result ON TABLE revision_answer TYPE string ASSERT $value IN ['right', 'partly', 'wrong'];
DEFINE FIELD IF NOT EXISTS log_key ON TABLE revision_answer TYPE string;
DEFINE FIELD IF NOT EXISTS ms ON TABLE revision_answer TYPE option<int>;
DEFINE FIELD IF NOT EXISTS created_at ON TABLE revision_answer TYPE datetime DEFAULT time::now() READONLY;
DEFINE INDEX IF NOT EXISTS revision_answer_user_idx ON TABLE revision_answer FIELDS user_id, course_code;
DEFINE INDEX IF NOT EXISTS revision_answer_course_idx ON TABLE revision_answer FIELDS course_code;

DEFINE TABLE IF NOT EXISTS revision_notes SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id ON TABLE revision_notes TYPE string;
DEFINE FIELD IF NOT EXISTS course_code ON TABLE revision_notes TYPE string;
DEFINE FIELD IF NOT EXISTS module_no ON TABLE revision_notes TYPE int;
DEFINE FIELD IF NOT EXISTS status ON TABLE revision_notes TYPE string ASSERT $value IN ['making', 'ready', 'failed'];
DEFINE FIELD IF NOT EXISTS run ON TABLE revision_notes TYPE string;
DEFINE FIELD IF NOT EXISTS error ON TABLE revision_notes TYPE option<string>;
DEFINE FIELD IF NOT EXISTS queued_at ON TABLE revision_notes TYPE datetime;
DEFINE FIELD IF NOT EXISTS made_at ON TABLE revision_notes TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS covered ON TABLE revision_notes TYPE option<object> FLEXIBLE;
DEFINE FIELD IF NOT EXISTS notes ON TABLE revision_notes TYPE option<object> FLEXIBLE;
DEFINE INDEX IF NOT EXISTS revision_notes_uniq ON TABLE revision_notes FIELDS user_id, course_code, module_no UNIQUE;
DEFINE INDEX IF NOT EXISTS revision_notes_course_idx ON TABLE revision_notes FIELDS course_code;

DEFINE EVENT IF NOT EXISTS course_cascade_delete_revision ON TABLE course WHEN $event = "DELETE" THEN {
    DELETE revision_run WHERE course_code = $before.course_code;
    DELETE revision_answer WHERE course_code = $before.course_code;
    DELETE revision_notes WHERE course_code = $before.course_code;
};
"""
