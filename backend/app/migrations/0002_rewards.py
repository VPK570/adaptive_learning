"""Learning data (#98) and rewards (#99).

- `llm_call`: one row per LLM request (prompt, response, model, latency, tokens, retrieval,
  citations, verification). Written by `app.llm_calls`.
- `learning_event` (from 0001) gets indexes by event type and by student over time.
- `reward_event`, `student_reward`, `user_badge`: XP ledger, per-course rollup, badges
  (see `app.rewards`). The unique index on reward_event is what makes awards idempotent.
- The course cascade is redefined to cover the new course-scoped tables.

Every statement is idempotent, like the baseline. Do not edit once deployed.
"""

SQL = """
DEFINE TABLE IF NOT EXISTS llm_call SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id ON TABLE llm_call TYPE option<string>;
DEFINE FIELD IF NOT EXISTS course_code ON TABLE llm_call TYPE option<string>;
DEFINE FIELD IF NOT EXISTS prompt_id ON TABLE llm_call TYPE string;
DEFINE FIELD IF NOT EXISTS prompt_version ON TABLE llm_call TYPE string;
DEFINE FIELD IF NOT EXISTS purpose ON TABLE llm_call TYPE string;
DEFINE FIELD IF NOT EXISTS provider ON TABLE llm_call TYPE option<string>;
DEFINE FIELD IF NOT EXISTS model ON TABLE llm_call TYPE option<string>;
DEFINE FIELD IF NOT EXISTS temperature ON TABLE llm_call TYPE option<float>;
DEFINE FIELD IF NOT EXISTS max_tokens ON TABLE llm_call TYPE option<int>;
DEFINE FIELD IF NOT EXISTS prompt_messages ON TABLE llm_call TYPE any;
DEFINE FIELD IF NOT EXISTS response_text ON TABLE llm_call TYPE option<string>;
DEFINE FIELD IF NOT EXISTS latency_ms ON TABLE llm_call TYPE option<int>;
DEFINE FIELD IF NOT EXISTS prompt_tokens ON TABLE llm_call TYPE option<int>;
DEFINE FIELD IF NOT EXISTS completion_tokens ON TABLE llm_call TYPE option<int>;
DEFINE FIELD IF NOT EXISTS cost_usd ON TABLE llm_call TYPE option<float>;
DEFINE FIELD IF NOT EXISTS retrieval ON TABLE llm_call TYPE any;
DEFINE FIELD IF NOT EXISTS citations ON TABLE llm_call TYPE any;
DEFINE FIELD IF NOT EXISTS out_of_scope ON TABLE llm_call TYPE option<bool>;
DEFINE FIELD IF NOT EXISTS refused ON TABLE llm_call TYPE option<bool>;
DEFINE FIELD IF NOT EXISTS verified ON TABLE llm_call TYPE option<bool>;
DEFINE FIELD IF NOT EXISTS verification ON TABLE llm_call TYPE any;
DEFINE FIELD IF NOT EXISTS error ON TABLE llm_call TYPE option<string>;
DEFINE FIELD IF NOT EXISTS created_at ON TABLE llm_call TYPE datetime DEFAULT time::now() READONLY;
DEFINE INDEX IF NOT EXISTS llm_course_time_idx ON TABLE llm_call FIELDS course_code, created_at;
DEFINE INDEX IF NOT EXISTS llm_purpose_time_idx ON TABLE llm_call FIELDS purpose, created_at;
DEFINE INDEX IF NOT EXISTS llm_prompt_idx ON TABLE llm_call FIELDS prompt_id, prompt_version;

DEFINE INDEX IF NOT EXISTS learning_event_type_idx ON TABLE learning_event FIELDS event_type, timestamp;
DEFINE INDEX IF NOT EXISTS learning_event_student_time_idx ON TABLE learning_event FIELDS student_id, timestamp;

DEFINE TABLE IF NOT EXISTS reward_event SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id ON TABLE reward_event TYPE string;
DEFINE FIELD IF NOT EXISTS course_code ON TABLE reward_event TYPE string;
DEFINE FIELD IF NOT EXISTS kind ON TABLE reward_event TYPE string;
DEFINE FIELD IF NOT EXISTS points ON TABLE reward_event TYPE int;
DEFINE FIELD IF NOT EXISTS source_type ON TABLE reward_event TYPE string;
DEFINE FIELD IF NOT EXISTS source_id ON TABLE reward_event TYPE string;
DEFINE FIELD IF NOT EXISTS created_at ON TABLE reward_event TYPE datetime DEFAULT time::now() READONLY;
DEFINE INDEX IF NOT EXISTS reward_event_source_uniq ON TABLE reward_event
    FIELDS user_id, course_code, source_type, source_id, kind UNIQUE;
DEFINE INDEX IF NOT EXISTS reward_event_course_time_idx ON TABLE reward_event FIELDS course_code, created_at;
DEFINE INDEX IF NOT EXISTS reward_event_user_course_idx ON TABLE reward_event FIELDS user_id, course_code;

DEFINE TABLE IF NOT EXISTS student_reward SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id ON TABLE student_reward TYPE string;
DEFINE FIELD IF NOT EXISTS course_code ON TABLE student_reward TYPE string;
DEFINE FIELD IF NOT EXISTS xp_total ON TABLE student_reward TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS streak_days ON TABLE student_reward TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS best_streak ON TABLE student_reward TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS last_active_date ON TABLE student_reward TYPE option<string>;
DEFINE FIELD IF NOT EXISTS xp_day ON TABLE student_reward TYPE option<string>;
DEFINE FIELD IF NOT EXISTS xp_today ON TABLE student_reward TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS chat_xp_today ON TABLE student_reward TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS flashcard_xp_today ON TABLE student_reward TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS rev ON TABLE student_reward TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS updated_at ON TABLE student_reward TYPE datetime DEFAULT time::now();
DEFINE INDEX IF NOT EXISTS student_reward_user_course_uniq ON TABLE student_reward FIELDS user_id, course_code UNIQUE;
DEFINE INDEX IF NOT EXISTS student_reward_course_xp_idx ON TABLE student_reward FIELDS course_code, xp_total;

DEFINE TABLE IF NOT EXISTS user_badge SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id ON TABLE user_badge TYPE string;
DEFINE FIELD IF NOT EXISTS course_code ON TABLE user_badge TYPE string;
DEFINE FIELD IF NOT EXISTS badge_code ON TABLE user_badge TYPE string;
DEFINE FIELD IF NOT EXISTS earned_at ON TABLE user_badge TYPE datetime DEFAULT time::now() READONLY;
DEFINE INDEX IF NOT EXISTS user_badge_uniq ON TABLE user_badge FIELDS user_id, course_code, badge_code UNIQUE;

DEFINE EVENT OVERWRITE course_cascade_delete ON TABLE course WHEN $event = "DELETE" THEN {
    DELETE text_chunk WHERE course_code = $before.course_code;
    DELETE image_chunk WHERE course_code = $before.course_code;
    DELETE curriculum_chunk WHERE course_code = $before.course_code;
    DELETE course_topic WHERE course_code = $before.course_code;
    DELETE course_module WHERE course_code = $before.course_code;
    DELETE course_outcome WHERE course_code = $before.course_code;
    DELETE curriculum_draft WHERE course_code = $before.course_code;
    DELETE knowledge_state WHERE course_code = $before.course_code;
    DELETE question_log WHERE course_code = $before.course_code;
    DELETE topic_prerequisite WHERE course_code = $before.course_code;
    DELETE enrollment WHERE course_code = $before.course_code;
    DELETE document WHERE course_code = $before.course_code;
    DELETE quiz WHERE course_code = $before.course_code;
    DELETE quiz_draft WHERE course_code = $before.course_code;
    DELETE flashcard_set WHERE course_code = $before.course_code;
    DELETE chat_message WHERE course_code = $before.course_code;
    DELETE chat_image WHERE course_code = $before.course_code;
    DELETE query_log WHERE course_code = $before.course_code;
    DELETE assessment WHERE course_code = $before.course_code;
    DELETE assessment_attempt WHERE course_code = $before.course_code;
    DELETE learning_event WHERE course_code = $before.course_code;
    DELETE ingest_task WHERE course_code = $before.course_code;
    DELETE llm_call WHERE course_code = $before.course_code;
    DELETE reward_event WHERE course_code = $before.course_code;
    DELETE student_reward WHERE course_code = $before.course_code;
    DELETE user_badge WHERE course_code = $before.course_code;
};
"""
