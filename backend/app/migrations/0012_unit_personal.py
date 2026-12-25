"""A student's own version of a unit's cards and quiz (#211).

- `unit_personal`: one row per student and unit, made once. It holds no cards or questions: only the order of
  the shared items (`item_order`), which round 2 cards come early (`early`), and other words for some
  questions (`wording`: item_id, the `rev` they were written for, question).
- `unit_cards.personal`: the rounds were started with it. One that was ready later isn't used in them.

Every statement is idempotent; `[*]` needs OVERWRITE, as in 0009. Do not edit once deployed.
"""

SQL = """
DEFINE TABLE IF NOT EXISTS unit_personal SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id ON TABLE unit_personal TYPE string;
DEFINE FIELD IF NOT EXISTS course_code ON TABLE unit_personal TYPE string;
DEFINE FIELD IF NOT EXISTS unit_id ON TABLE unit_personal TYPE string;
DEFINE FIELD IF NOT EXISTS status ON TABLE unit_personal TYPE string ASSERT $value IN ['making', 'ready', 'failed'];
DEFINE FIELD IF NOT EXISTS item_order ON TABLE unit_personal TYPE array<string> DEFAULT [];
DEFINE FIELD IF NOT EXISTS early ON TABLE unit_personal TYPE array<string> DEFAULT [];
DEFINE FIELD IF NOT EXISTS wording ON TABLE unit_personal TYPE array<object> DEFAULT [];
DEFINE FIELD OVERWRITE wording[*] ON TABLE unit_personal TYPE object FLEXIBLE;
DEFINE FIELD IF NOT EXISTS created_at ON TABLE unit_personal TYPE datetime DEFAULT time::now() READONLY;
DEFINE INDEX IF NOT EXISTS unit_personal_uniq ON TABLE unit_personal FIELDS user_id, unit_id UNIQUE;
DEFINE INDEX IF NOT EXISTS unit_personal_unit_idx ON TABLE unit_personal FIELDS unit_id;
DEFINE INDEX IF NOT EXISTS unit_personal_course_idx ON TABLE unit_personal FIELDS course_code;

DEFINE FIELD IF NOT EXISTS personal ON TABLE unit_cards TYPE option<bool>;

DEFINE EVENT IF NOT EXISTS unit_cascade_delete_personal ON TABLE unit WHEN $event = "DELETE" THEN {
    DELETE unit_personal WHERE unit_id = <string> $before.id;
};
DEFINE EVENT IF NOT EXISTS course_cascade_delete_personal ON TABLE course WHEN $event = "DELETE" THEN {
    DELETE unit_personal WHERE course_code = $before.course_code;
};
"""
