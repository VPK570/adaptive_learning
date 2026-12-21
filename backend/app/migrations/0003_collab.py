"""Collaboration base (VIT Collab Hub port, see docs/COLLAB_PORT.md and app/collab.py).

- `user` gets optional profile fields (skills, github_username, reg_no, bio). They are
  `option<...>`, so rows created before this migration stay valid.
- `project`, `project_member`: projects and their teams. Every non-mentor member holds a
  numbered seat and (project_id, seat) is UNIQUE, which is what enforces the team-size cap.
- `notification`: in-app notifications. `open_dedupe_key` holds the dedupe key while the
  notification is unread (NONE once read or when there is no key), and the unique index on
  (user_email, open_dedupe_key) makes `notify(dedupe_key=...)` race-free.
- A project may be linked to a course (`project.course_code`), so projects are course-scoped:
  the course cascade is redefined to delete them, and deleting a project deletes its members.

Every statement is idempotent, like the baseline. Do not edit once deployed.
"""

SQL = """
DEFINE FIELD IF NOT EXISTS skills ON TABLE user TYPE option<array<string>>;
DEFINE FIELD IF NOT EXISTS github_username ON TABLE user TYPE option<string>;
DEFINE FIELD IF NOT EXISTS reg_no ON TABLE user TYPE option<string>;
DEFINE FIELD IF NOT EXISTS bio ON TABLE user TYPE option<string>;

DEFINE TABLE IF NOT EXISTS project SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS project_id ON TABLE project TYPE string;
DEFINE FIELD IF NOT EXISTS title ON TABLE project TYPE string;
DEFINE FIELD IF NOT EXISTS description ON TABLE project TYPE string DEFAULT '';
DEFINE FIELD IF NOT EXISTS kind ON TABLE project TYPE string DEFAULT 'student';
DEFINE FIELD IF NOT EXISTS status ON TABLE project TYPE string DEFAULT 'active';
DEFINE FIELD IF NOT EXISTS owner_email ON TABLE project TYPE string;
DEFINE FIELD IF NOT EXISTS course_code ON TABLE project TYPE option<string>;
DEFINE FIELD IF NOT EXISTS topic_names ON TABLE project TYPE array<string> DEFAULT [];
DEFINE FIELD IF NOT EXISTS required_skills ON TABLE project TYPE array<string> DEFAULT [];
DEFINE FIELD IF NOT EXISTS max_members ON TABLE project TYPE int;
DEFINE FIELD IF NOT EXISTS join_code ON TABLE project TYPE string;
DEFINE FIELD IF NOT EXISTS created_at ON TABLE project TYPE datetime DEFAULT time::now();
DEFINE FIELD IF NOT EXISTS updated_at ON TABLE project TYPE datetime DEFAULT time::now();
DEFINE INDEX IF NOT EXISTS project_id_idx ON TABLE project FIELDS project_id UNIQUE;
DEFINE INDEX IF NOT EXISTS project_join_code_idx ON TABLE project FIELDS join_code UNIQUE;
DEFINE INDEX IF NOT EXISTS project_owner_idx ON TABLE project FIELDS owner_email;
DEFINE INDEX IF NOT EXISTS project_course_idx ON TABLE project FIELDS course_code;

DEFINE TABLE IF NOT EXISTS project_member SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS project_id ON TABLE project_member TYPE string;
DEFINE FIELD IF NOT EXISTS user_email ON TABLE project_member TYPE string;
DEFINE FIELD IF NOT EXISTS role ON TABLE project_member TYPE string;
-- "1"..max_members for members/owner, "mentor:<email>" for mentors; UNIQUE caps the team size
DEFINE FIELD IF NOT EXISTS seat ON TABLE project_member TYPE string;
DEFINE FIELD IF NOT EXISTS joined_at ON TABLE project_member TYPE datetime DEFAULT time::now();
DEFINE INDEX IF NOT EXISTS project_member_unique ON TABLE project_member FIELDS project_id, user_email UNIQUE;
DEFINE INDEX IF NOT EXISTS project_member_user_idx ON TABLE project_member FIELDS user_email;
DEFINE INDEX IF NOT EXISTS project_member_seat_idx ON TABLE project_member FIELDS project_id, seat UNIQUE;

DEFINE TABLE IF NOT EXISTS notification SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_email ON TABLE notification TYPE string;
DEFINE FIELD IF NOT EXISTS kind ON TABLE notification TYPE string;
DEFINE FIELD IF NOT EXISTS title ON TABLE notification TYPE string;
DEFINE FIELD IF NOT EXISTS body ON TABLE notification TYPE string DEFAULT '';
DEFINE FIELD IF NOT EXISTS link ON TABLE notification TYPE option<string>;
DEFINE FIELD IF NOT EXISTS dedupe_key ON TABLE notification TYPE option<string>;
DEFINE FIELD IF NOT EXISTS open_dedupe_key ON TABLE notification TYPE option<string>;
DEFINE FIELD IF NOT EXISTS read ON TABLE notification TYPE bool DEFAULT false;
DEFINE FIELD IF NOT EXISTS created_at ON TABLE notification TYPE datetime DEFAULT time::now();
DEFINE INDEX IF NOT EXISTS notification_user_idx ON TABLE notification FIELDS user_email, read;
DEFINE INDEX IF NOT EXISTS notification_open_dedupe_uniq ON TABLE notification
    FIELDS user_email, open_dedupe_key UNIQUE;

DEFINE EVENT OVERWRITE project_cascade_delete ON TABLE project WHEN $event = "DELETE" THEN {
    DELETE project_member WHERE project_id = $before.project_id;
};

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
    DELETE project WHERE course_code = $before.course_code;
};
"""
