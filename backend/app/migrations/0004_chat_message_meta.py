"""Chat answers keep what the student saw live (#165).

- `sources`: the cited sources shown under the answer (title, page, file_url, ...).
- `verified` / `verification_reason`: drive the "may not be based on your course materials" banner.
- `redacted`: parts of the answer were held back by the output guardrails.
- `stopped`: the student pressed Stop; the partial answer is kept with this flag.

All are `option<...>`, so messages saved before this migration stay valid.
Every statement is idempotent, like the baseline. Do not edit once deployed.
"""

SQL = """
DEFINE FIELD IF NOT EXISTS sources ON TABLE chat_message TYPE option<array>;
DEFINE FIELD IF NOT EXISTS sources[*].source_title ON TABLE chat_message TYPE string;
DEFINE FIELD IF NOT EXISTS sources[*].page ON TABLE chat_message TYPE string;
DEFINE FIELD IF NOT EXISTS sources[*].content_type ON TABLE chat_message TYPE string;
DEFINE FIELD IF NOT EXISTS sources[*].has_image ON TABLE chat_message TYPE bool;
DEFINE FIELD IF NOT EXISTS sources[*].file_url ON TABLE chat_message TYPE option<string>;
DEFINE FIELD IF NOT EXISTS verified ON TABLE chat_message TYPE option<bool>;
DEFINE FIELD IF NOT EXISTS verification_reason ON TABLE chat_message TYPE option<string>;
DEFINE FIELD IF NOT EXISTS redacted ON TABLE chat_message TYPE option<bool>;
DEFINE FIELD IF NOT EXISTS stopped ON TABLE chat_message TYPE option<bool>;
"""
