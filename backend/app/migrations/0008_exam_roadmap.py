"""Tables of the exam roadmap (#188, #192).

- `unit`: a small part of a module, in reading order. `topics` holds topic names, like the learner
  model: topic ids change when a syllabus is approved again. `pages` says what to read, one range per
  document. Students only see units with status 'published'.
- `exam`: which modules (`course_module.module_no`) CAT1, CAT2 and FAT cover.
- `unit_progress`: when a student finished each part of a unit; NONE = not yet.
- `highlight`: text a student marked in a document. `position` is whatever the reader needs to draw it.
- `study_time`: active seconds per student, course, activity and UTC day.
- `study_clock`: until when a student's time is already counted, over all courses, so that two open
  tabs don't count the same minute twice.

A document gets a new id when its file is uploaded again, so its title is stored next to the id.
The course cascade has its own event, as in 0005. Every statement is idempotent.
Do not edit once deployed.
"""

SQL = """
DEFINE TABLE IF NOT EXISTS unit SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS course_code ON TABLE unit TYPE string;
DEFINE FIELD IF NOT EXISTS module_no ON TABLE unit TYPE int;
DEFINE FIELD IF NOT EXISTS position ON TABLE unit TYPE int;
DEFINE FIELD IF NOT EXISTS title ON TABLE unit TYPE string;
DEFINE FIELD IF NOT EXISTS topics ON TABLE unit TYPE array<string> DEFAULT [];
DEFINE FIELD IF NOT EXISTS pages ON TABLE unit TYPE array<object> DEFAULT [];
DEFINE FIELD IF NOT EXISTS pages[*].document_id ON TABLE unit TYPE string;
DEFINE FIELD IF NOT EXISTS pages[*].document ON TABLE unit TYPE string;
DEFINE FIELD IF NOT EXISTS pages[*].first ON TABLE unit TYPE int ASSERT $value >= 1;
DEFINE FIELD IF NOT EXISTS pages[*].last ON TABLE unit TYPE int ASSERT $value >= 1;
DEFINE FIELD IF NOT EXISTS status ON TABLE unit TYPE string DEFAULT 'draft' ASSERT $value IN ['draft', 'published'];
DEFINE FIELD IF NOT EXISTS created_at ON TABLE unit TYPE datetime DEFAULT time::now() READONLY;
DEFINE FIELD IF NOT EXISTS updated_at ON TABLE unit TYPE datetime VALUE time::now();
DEFINE INDEX IF NOT EXISTS unit_course_idx ON TABLE unit FIELDS course_code, module_no, position;

DEFINE TABLE IF NOT EXISTS exam SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS course_code ON TABLE exam TYPE string;
DEFINE FIELD IF NOT EXISTS name ON TABLE exam TYPE string ASSERT $value IN ['CAT1', 'CAT2', 'FAT'];
DEFINE FIELD IF NOT EXISTS modules ON TABLE exam TYPE array<int> DEFAULT [];
DEFINE FIELD IF NOT EXISTS confirmed ON TABLE exam TYPE bool DEFAULT false;
DEFINE FIELD IF NOT EXISTS updated_at ON TABLE exam TYPE datetime VALUE time::now();
DEFINE INDEX IF NOT EXISTS exam_course_name_uniq ON TABLE exam FIELDS course_code, name UNIQUE;

DEFINE TABLE IF NOT EXISTS unit_progress SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id ON TABLE unit_progress TYPE string;
DEFINE FIELD IF NOT EXISTS course_code ON TABLE unit_progress TYPE string;
DEFINE FIELD IF NOT EXISTS unit_id ON TABLE unit_progress TYPE string;
DEFINE FIELD IF NOT EXISTS read_at ON TABLE unit_progress TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS flashcards_at ON TABLE unit_progress TYPE option<datetime>;
DEFINE FIELD IF NOT EXISTS quiz_at ON TABLE unit_progress TYPE option<datetime>;
DEFINE INDEX IF NOT EXISTS unit_progress_uniq ON TABLE unit_progress FIELDS user_id, unit_id UNIQUE;
DEFINE INDEX IF NOT EXISTS unit_progress_course_idx ON TABLE unit_progress FIELDS course_code;
DEFINE INDEX IF NOT EXISTS unit_progress_unit_idx ON TABLE unit_progress FIELDS unit_id;

DEFINE TABLE IF NOT EXISTS highlight SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id ON TABLE highlight TYPE string;
DEFINE FIELD IF NOT EXISTS course_code ON TABLE highlight TYPE string;
DEFINE FIELD IF NOT EXISTS document_id ON TABLE highlight TYPE string;
DEFINE FIELD IF NOT EXISTS document ON TABLE highlight TYPE string;
DEFINE FIELD IF NOT EXISTS page ON TABLE highlight TYPE int ASSERT $value >= 1;
DEFINE FIELD IF NOT EXISTS text ON TABLE highlight TYPE string;
DEFINE FIELD IF NOT EXISTS position ON TABLE highlight TYPE option<object> FLEXIBLE;
DEFINE FIELD IF NOT EXISTS created_at ON TABLE highlight TYPE datetime DEFAULT time::now() READONLY;
DEFINE INDEX IF NOT EXISTS highlight_user_idx ON TABLE highlight FIELDS user_id, course_code, document;
DEFINE INDEX IF NOT EXISTS highlight_course_idx ON TABLE highlight FIELDS course_code;

DEFINE TABLE IF NOT EXISTS study_time SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id ON TABLE study_time TYPE string;
DEFINE FIELD IF NOT EXISTS course_code ON TABLE study_time TYPE string;
DEFINE FIELD IF NOT EXISTS activity ON TABLE study_time TYPE string
    ASSERT $value IN ['reading', 'chat', 'flashcards', 'quiz'];
DEFINE FIELD IF NOT EXISTS day ON TABLE study_time TYPE string;
DEFINE FIELD IF NOT EXISTS seconds ON TABLE study_time TYPE int DEFAULT 0 ASSERT $value >= 0;
DEFINE INDEX IF NOT EXISTS study_time_uniq ON TABLE study_time FIELDS user_id, course_code, day, activity UNIQUE;
DEFINE INDEX IF NOT EXISTS study_time_course_idx ON TABLE study_time FIELDS course_code;

DEFINE TABLE IF NOT EXISTS study_clock SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id ON TABLE study_clock TYPE string;
DEFINE FIELD IF NOT EXISTS counted_until ON TABLE study_clock TYPE datetime;
DEFINE INDEX IF NOT EXISTS study_clock_uniq ON TABLE study_clock FIELDS user_id UNIQUE;

DEFINE EVENT IF NOT EXISTS unit_cascade_delete ON TABLE unit WHEN $event = "DELETE" THEN {
    DELETE unit_progress WHERE unit_id = <string> $before.id;
};
DEFINE EVENT IF NOT EXISTS course_cascade_delete_roadmap ON TABLE course WHEN $event = "DELETE" THEN {
    DELETE unit WHERE course_code = $before.course_code;
    DELETE exam WHERE course_code = $before.course_code;
    DELETE unit_progress WHERE course_code = $before.course_code;
    DELETE highlight WHERE course_code = $before.course_code;
    DELETE study_time WHERE course_code = $before.course_code;
};
"""
