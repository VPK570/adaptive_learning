"""Skipping a unit by passing its skip quiz (#207).

- `unit_progress.skip_items`: the questions the student's skip quiz had. Set when it starts, so it also
  says that the one try is used, even if the quiz is never finished.
- `unit_progress.skipped_at`: when the student passed it. The steps they didn't do keep no date of their own.
- `quiz.skip`: the saved quiz was a skip quiz, not the unit's own one.

Every statement is idempotent. Do not edit once deployed.
"""

SQL = """
DEFINE FIELD IF NOT EXISTS skip_items ON TABLE unit_progress TYPE option<array<string>>;
DEFINE FIELD IF NOT EXISTS skipped_at ON TABLE unit_progress TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS skip ON TABLE quiz TYPE option<bool>;
"""
