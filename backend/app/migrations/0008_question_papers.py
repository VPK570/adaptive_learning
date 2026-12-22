"""Saved question papers (#170).

- `question_paper`: one row per generated paper, owned by the faculty who generated it.
  `paper` holds the paper as the generator returns it (sections -> questions) and is edited in
  place; `spec` keeps what is needed to regenerate a single question (topics, difficulty).
  `rev` is bumped on every write so concurrent edits are detected (optimistic concurrency).
- The course cascade gets its own event for this table instead of redefining
  `course_cascade_delete`, so this migration does not clash with others that redefine it.

Every statement is idempotent, like the baseline. Do not edit once deployed.
"""

SQL = """
DEFINE TABLE IF NOT EXISTS question_paper SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS paper_id ON TABLE question_paper TYPE string;
DEFINE FIELD IF NOT EXISTS course_code ON TABLE question_paper TYPE string;
DEFINE FIELD IF NOT EXISTS owner_email ON TABLE question_paper TYPE string;
DEFINE FIELD IF NOT EXISTS title ON TABLE question_paper TYPE string;
DEFINE FIELD IF NOT EXISTS total_marks ON TABLE question_paper TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS duration_mins ON TABLE question_paper TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS question_count ON TABLE question_paper TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS paper ON TABLE question_paper TYPE any;
DEFINE FIELD IF NOT EXISTS spec ON TABLE question_paper TYPE any;
DEFINE FIELD IF NOT EXISTS rev ON TABLE question_paper TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS created_at ON TABLE question_paper TYPE datetime DEFAULT time::now() READONLY;
DEFINE FIELD IF NOT EXISTS updated_at ON TABLE question_paper TYPE datetime DEFAULT time::now();
DEFINE INDEX IF NOT EXISTS question_paper_id_uniq ON TABLE question_paper FIELDS paper_id UNIQUE;
DEFINE INDEX IF NOT EXISTS question_paper_owner_course_idx ON TABLE question_paper
    FIELDS owner_email, course_code, created_at;

DEFINE EVENT IF NOT EXISTS course_cascade_delete_papers ON TABLE course WHEN $event = "DELETE" THEN {
    DELETE question_paper WHERE course_code = $before.course_code;
};
"""
