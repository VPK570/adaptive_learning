"""Flashcards and quiz of a unit (#202, #203, #206).

- `unit_content`: how far making a unit's cards and questions is, one row per unit with the unit's key.
  Every request to make them has a new `run`; a worker whose run was replaced meanwhile writes nothing.
  `basis` is a hash of the topics and pages they were made from.
- `unit_item`: the cards and questions every student gets. `round` is the flashcard round a card is new in.
  `rev` counts the changes.
- `unit_cards`: one student's flashcard rounds in a unit. `cards` holds copies, so that editing an item
  doesn't change what was answered. `laps` are the rounds and redos so far: which of the cards, in order,
  and the ratings. `rev` counts the changes.
- `quiz.unit_id`: the unit a saved quiz belongs to; NONE for free practice.

The cascades have their own events, as in 0005 and 0008. Every statement is idempotent;
`[*]` needs OVERWRITE because defining the array defines it too, without FLEXIBLE.
Do not edit once deployed.
"""

SQL = """
DEFINE TABLE IF NOT EXISTS unit_content SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS course_code ON TABLE unit_content TYPE string;
DEFINE FIELD IF NOT EXISTS unit_id ON TABLE unit_content TYPE string;
DEFINE FIELD IF NOT EXISTS status ON TABLE unit_content TYPE string ASSERT $value IN ['making', 'ready', 'failed'];
DEFINE FIELD IF NOT EXISTS run ON TABLE unit_content TYPE string;
DEFINE FIELD IF NOT EXISTS error ON TABLE unit_content TYPE option<string>;
DEFINE FIELD IF NOT EXISTS basis ON TABLE unit_content TYPE option<string>;
DEFINE FIELD IF NOT EXISTS updated_at ON TABLE unit_content TYPE datetime VALUE time::now();
DEFINE INDEX IF NOT EXISTS unit_content_course_idx ON TABLE unit_content FIELDS course_code;

DEFINE TABLE IF NOT EXISTS unit_item SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS course_code ON TABLE unit_item TYPE string;
DEFINE FIELD IF NOT EXISTS unit_id ON TABLE unit_item TYPE string;
DEFINE FIELD IF NOT EXISTS kind ON TABLE unit_item TYPE string ASSERT $value IN ['card', 'question'];
DEFINE FIELD IF NOT EXISTS position ON TABLE unit_item TYPE int;
DEFINE FIELD IF NOT EXISTS round ON TABLE unit_item TYPE option<int>;
DEFINE FIELD IF NOT EXISTS topic ON TABLE unit_item TYPE string;
DEFINE FIELD IF NOT EXISTS bloom_level ON TABLE unit_item TYPE int ASSERT $value >= 1 AND $value <= 6;
DEFINE FIELD IF NOT EXISTS question ON TABLE unit_item TYPE string;
DEFINE FIELD IF NOT EXISTS answer ON TABLE unit_item TYPE option<string>;
DEFINE FIELD IF NOT EXISTS options ON TABLE unit_item TYPE option<array<string>>;
DEFINE FIELD IF NOT EXISTS correct_index ON TABLE unit_item TYPE option<int>;
DEFINE FIELD IF NOT EXISTS explanation ON TABLE unit_item TYPE option<string>;
DEFINE FIELD IF NOT EXISTS source ON TABLE unit_item TYPE object FLEXIBLE;
DEFINE FIELD IF NOT EXISTS edited ON TABLE unit_item TYPE bool DEFAULT false;
DEFINE FIELD IF NOT EXISTS rev ON TABLE unit_item TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS updated_at ON TABLE unit_item TYPE datetime VALUE time::now();
DEFINE INDEX IF NOT EXISTS unit_item_unit_idx ON TABLE unit_item FIELDS unit_id, kind, position;
DEFINE INDEX IF NOT EXISTS unit_item_course_idx ON TABLE unit_item FIELDS course_code;

DEFINE TABLE IF NOT EXISTS unit_cards SCHEMAFULL;
DEFINE FIELD IF NOT EXISTS user_id ON TABLE unit_cards TYPE string;
DEFINE FIELD IF NOT EXISTS course_code ON TABLE unit_cards TYPE string;
DEFINE FIELD IF NOT EXISTS unit_id ON TABLE unit_cards TYPE string;
DEFINE FIELD IF NOT EXISTS cards ON TABLE unit_cards TYPE array<object>;
DEFINE FIELD OVERWRITE cards[*] ON TABLE unit_cards TYPE object FLEXIBLE;
DEFINE FIELD IF NOT EXISTS laps ON TABLE unit_cards TYPE array<object>;
DEFINE FIELD OVERWRITE laps[*] ON TABLE unit_cards TYPE object FLEXIBLE;
DEFINE FIELD IF NOT EXISTS rev ON TABLE unit_cards TYPE int DEFAULT 0;
DEFINE FIELD IF NOT EXISTS created_at ON TABLE unit_cards TYPE datetime DEFAULT time::now() READONLY;
DEFINE INDEX IF NOT EXISTS unit_cards_uniq ON TABLE unit_cards FIELDS user_id, unit_id UNIQUE;
DEFINE INDEX IF NOT EXISTS unit_cards_unit_idx ON TABLE unit_cards FIELDS unit_id;
DEFINE INDEX IF NOT EXISTS unit_cards_course_idx ON TABLE unit_cards FIELDS course_code;

DEFINE FIELD IF NOT EXISTS unit_id ON TABLE quiz TYPE option<string>;

DEFINE EVENT IF NOT EXISTS unit_cascade_delete_practice ON TABLE unit WHEN $event = "DELETE" THEN {
    DELETE unit_content WHERE unit_id = <string> $before.id;
    DELETE unit_item WHERE unit_id = <string> $before.id;
    DELETE unit_cards WHERE unit_id = <string> $before.id;
};
DEFINE EVENT IF NOT EXISTS course_cascade_delete_practice ON TABLE course WHEN $event = "DELETE" THEN {
    DELETE unit_content WHERE course_code = $before.course_code;
    DELETE unit_item WHERE course_code = $before.course_code;
    DELETE unit_cards WHERE course_code = $before.course_code;
};
"""
