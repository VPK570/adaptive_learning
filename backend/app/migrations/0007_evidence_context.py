"""How independent each graded answer was, stored next to the mastery update it caused.

`question_log` has one row per mastery update. These fields let other learner models be compared
offline on the same answers (see app/evidence.py); nothing reads them to teach or grade.

- `item_id`: key of the question's or card's text, as in `learning_event`.
- `p_before` / `p_predicted` / `p_after`: P(known) after forgetting, the P(correct) the model
  expected, and P(known) after the update.
- `evidence`: tutor help before the answer, answer time, and where the answer came from.

Rows written before this migration keep NONE. Every statement is idempotent.
"""

SQL = """
DEFINE FIELD IF NOT EXISTS item_id ON TABLE question_log TYPE option<string>;
DEFINE FIELD IF NOT EXISTS p_before ON TABLE question_log TYPE option<float>;
DEFINE FIELD IF NOT EXISTS p_predicted ON TABLE question_log TYPE option<float>;
DEFINE FIELD IF NOT EXISTS p_after ON TABLE question_log TYPE option<float>;
DEFINE FIELD IF NOT EXISTS evidence ON TABLE question_log TYPE option<object> FLEXIBLE;
"""
