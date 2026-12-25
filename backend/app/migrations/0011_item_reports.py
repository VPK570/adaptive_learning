"""Reported cards and questions (#209).

- `unit_item.removed_at`: faculty took the item out. The row stays, so that copies in rounds and quizzes that
  are under way can be told apart from copies of content that was made again (its rows are deleted).
- `unit_item.made`: how often it was replaced by a newly written one. A copy with another number is of
  another card or question that had the same id.
- `item_report`: one student's report. The unique index is what allows only one per student and item.
  `wording` is what the student saw, when that was not the shared text. `status`: open until faculty edit or
  remove the item (fixed) or dismiss the reports.

Every statement is idempotent. Do not edit once deployed.
"""

SQL = """
DEFINE FIELD IF NOT EXISTS removed_at ON TABLE unit_item TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS made ON TABLE unit_item TYPE option<int>;

DEFINE TABLE IF NOT EXISTS item_report SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id ON TABLE item_report TYPE string;
DEFINE FIELD IF NOT EXISTS course_code ON TABLE item_report TYPE string;
DEFINE FIELD IF NOT EXISTS item_id ON TABLE item_report TYPE string;
DEFINE FIELD IF NOT EXISTS reason ON TABLE item_report TYPE string
    ASSERT $value IN ['wrong_answer', 'ambiguous', 'unclear', 'not_in_notes', 'typo', 'other'];
DEFINE FIELD IF NOT EXISTS note ON TABLE item_report TYPE option<string>;
DEFINE FIELD IF NOT EXISTS wording ON TABLE item_report TYPE option<string>;
DEFINE FIELD IF NOT EXISTS status ON TABLE item_report TYPE string DEFAULT 'open'
    ASSERT $value IN ['open', 'fixed', 'dismissed'];
DEFINE FIELD IF NOT EXISTS created_at ON TABLE item_report TYPE datetime DEFAULT time::now() READONLY;
DEFINE INDEX IF NOT EXISTS item_report_uniq ON TABLE item_report FIELDS user_id, item_id UNIQUE;
DEFINE INDEX IF NOT EXISTS item_report_item_idx ON TABLE item_report FIELDS item_id;
DEFINE INDEX IF NOT EXISTS item_report_course_idx ON TABLE item_report FIELDS course_code, status;

DEFINE EVENT IF NOT EXISTS unit_item_cascade_delete_reports ON TABLE unit_item WHEN $event = "DELETE" THEN {
    DELETE item_report WHERE item_id = <string> $before.id;
};
DEFINE EVENT IF NOT EXISTS course_cascade_delete_reports ON TABLE course WHEN $event = "DELETE" THEN {
    DELETE item_report WHERE course_code = $before.course_code;
};
"""
