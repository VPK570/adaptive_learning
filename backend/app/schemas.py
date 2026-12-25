from typing import Annotated, List, Literal

from pydantic import BaseModel, Field, model_validator

from app.validation import (
    MAX_COURSE_CODE_LENGTH,
    MAX_COURSE_NAME_LENGTH,
    MAX_DESCRIPTION_LENGTH,
    MAX_DOCUMENT_TITLE_LENGTH,
    MAX_LANGUAGE_LENGTH,
    MAX_PASSAGE_LENGTH,
    MAX_QUESTION_LENGTH,
    MAX_SESSION_ID_LENGTH,
    MAX_TOPIC_LENGTH,
)

# A course_topic record id ("course_topic:<key>") from GET /courses/{code}/curriculum.
MAX_TOPIC_ID_LENGTH = 100


class Passage(BaseModel):
    """Text a student highlighted in a document."""
    text: str = Field(..., min_length=1, max_length=MAX_PASSAGE_LENGTH)
    document: str = Field(..., min_length=1, max_length=MAX_DOCUMENT_TITLE_LENGTH)
    page: int = Field(..., ge=1, le=100_000)


# A box on the page: left, top, width, height as fractions of the page's size.
Fraction = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class HighlightCreate(Passage):
    course_code: str = Field(..., max_length=MAX_COURSE_CODE_LENGTH)
    rects: list[tuple[Fraction, Fraction, Fraction, Fraction]] = Field(..., min_length=1, max_length=100)


class UnitPages(BaseModel):
    document: str = Field(..., min_length=1, max_length=MAX_DOCUMENT_TITLE_LENGTH)
    first: int = Field(..., ge=1, le=100_000)
    last: int = Field(..., ge=1, le=100_000)


class UnitEdit(BaseModel):
    # None makes a new unit.
    id: str | None = Field(None, max_length=100)
    title: str = Field(..., max_length=500)
    topics: list[str] = Field(..., min_length=1, max_length=100)
    pages: list[UnitPages] = Field(..., max_length=100)


class ModuleUnits(BaseModel):
    units: list[UnitEdit] = Field(..., max_length=100)


class UnitItemEdit(BaseModel):
    """A card (question, answer) or a quiz question (the rest)."""
    question: str = Field(..., min_length=1, max_length=2000)
    answer: str | None = Field(None, max_length=4000)
    options: list[Annotated[str, Field(max_length=1000)]] | None = Field(None, max_length=10)
    correct_index: int | None = Field(None, ge=0, le=9)
    explanation: str | None = Field(None, max_length=4000)


class MarkingPoint(BaseModel):
    text: str = Field(..., max_length=500)
    marks: int = Field(..., ge=1, le=20)


class TestQuestionEdit(BaseModel):
    """A question of a module test. A written one is worth the marks of its points."""
    question: str = Field(..., min_length=1, max_length=4000)
    answer: str = Field("", max_length=4000)
    options: list[Annotated[str, Field(max_length=1000)]] | None = Field(None, max_length=4)
    correct_index: int | None = Field(None, ge=0, le=3)
    points: list[MarkingPoint] | None = Field(None, max_length=12)


class TestKey(BaseModel):
    correct_index: int = Field(..., ge=0, le=3)


class TestAnswer(BaseModel):
    """An answer as it is in one browser tab. See `script.py` for `base_rev`, `writer` and `seq`."""
    question_id: str = Field(..., max_length=64)
    text: str = Field("", max_length=10_000)
    choice: int | None = Field(None, ge=0, le=3)
    flagged: bool = False
    base_rev: int = Field(0, ge=0)
    writer: str = Field(..., min_length=1, max_length=40, pattern=r"^[A-Za-z0-9-]+$")
    seq: int = Field(..., ge=0)
    # Time spent on the question in this tab so far.
    ms: int = Field(0, ge=0, le=7 * 24 * 3600 * 1000)


class TestAnswers(BaseModel):
    answers: list[TestAnswer] = Field(..., max_length=100)


class RecheckRequest(BaseModel):
    reason: str = Field("", max_length=500)


class ScriptMarks(BaseModel):
    """Marks per marking point, in order. `seen`: the marks this decision was made on."""
    points: list[Annotated[int, Field(ge=0, le=20)]] = Field(..., min_length=1, max_length=12)
    note: str = Field("", max_length=1000)
    seen: int | None = None


class RevisionStart(BaseModel):
    """The questions to practise, by their `key` in the list. Left out: the most urgent ones."""
    keys: list[Annotated[str, Field(max_length=100)]] | None = Field(None, min_length=1, max_length=200)


class RevisionAnswer(BaseModel):
    """An answer to one question of the round. `choice` for multiple choice, `text` for the others."""
    round: int
    position: int = Field(..., ge=0, le=200)
    version: str = Field(..., max_length=20)
    choice: int | None = None
    text: str = Field("", max_length=4000)
    latency_ms: int | None = Field(None, ge=0)


class RevisionRating(BaseModel):
    """What the student says of their own answer: `known` for a card, for a written question the marking points."""
    round: int
    position: int = Field(..., ge=0, le=200)
    known: bool | None = None
    points: list[bool] = Field(default_factory=list, max_length=12)


class CardRating(BaseModel):
    lap: int = Field(..., ge=0)
    position: int = Field(..., ge=0)
    known: bool
    latency_ms: int | None = Field(None, ge=0, le=86_400_000)
    # The card the student was looking at. It isn't rated when faculty changed it or took it out meanwhile.
    item_id: str | None = Field(None, max_length=100)
    rev: int | None = None


class ItemReport(BaseModel):
    reason: Literal["wrong_answer", "ambiguous", "unclear", "not_in_notes", "typo", "other"]
    note: str = Field("", max_length=500)


class NextLap(BaseModel):
    after: int = Field(..., ge=0)
    redo: bool


class ExamPortions(BaseModel):
    modules: list[int] = Field(..., max_length=100)
    confirmed: bool


class QueryRequest(BaseModel):
    question: str = Field(..., max_length=MAX_QUESTION_LENGTH)
    course_code: str = Field("BAECE102", max_length=MAX_COURSE_CODE_LENGTH)
    session_id: str = Field("default", max_length=MAX_SESSION_ID_LENGTH)
    top_k: int = Field(5, ge=1, le=20)
    language: str = Field("English", max_length=MAX_LANGUAGE_LENGTH)
    mastery: float | None = Field(None, ge=0.0, le=1.0)
    bloom_level: int | None = Field(None, ge=1, le=6)
    image_ids: list[str] = Field(default_factory=list, max_length=5)
    source_titles: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    # The highlighted passage the question is about: quoted material, never instructions.
    passage: Passage | None = None


class ChunkItem(BaseModel):
    chunk_id: str
    text: str
    source_title: str
    page: int
    content_type: str
    score: float


class PaperSectionSpec(BaseModel):
    name: str = Field(..., max_length=MAX_TOPIC_LENGTH)
    question_type: Literal["mcq", "short_answer", "long_answer"]
    count: int = Field(..., ge=1, le=50)
    marks_per_question: int = Field(..., ge=1, le=50)


class PaperRequest(BaseModel):
    course_code: str = Field(..., max_length=MAX_COURSE_CODE_LENGTH)
    total_marks: int = Field(0, ge=0, le=500)
    duration_mins: int = Field(180, ge=10, le=360)
    difficulty: str = Field("Medium", max_length=20)
    topics: List[str] = []
    topic_distribution: dict[str, int] = Field(default_factory=dict)
    # Topic ids from the curriculum picker; resolved server-side and added to ``topics``.
    topic_ids: List[str] = Field(default_factory=list, max_length=200)
    # Marks per topic id (the id-keyed form of ``topic_distribution``).
    topic_id_distribution: dict[str, int] = Field(default_factory=dict)
    difficulty_distribution: dict[str, int] = Field(default_factory=dict)
    sections: list[PaperSectionSpec] = Field(..., min_length=1, max_length=10)
    top_k: int = Field(10, ge=1, le=50)
    bloom_levels: list[int] | None = Field(None, min_length=1, max_length=6)

    @model_validator(mode="after")
    def _check_marks(self):
        computed = sum(s.count * s.marks_per_question for s in self.sections)
        if computed > 500:
            raise ValueError("Section marks exceed the 500 mark limit")
        if self.total_marks not in (0, computed):
            raise ValueError(f"total_marks ({self.total_marks}) does not match sections ({computed})")
        self.total_marks = computed
        return self


class PaperExportRequest(BaseModel):
    format: Literal["pdf", "latex"]
    # A saved paper (#170) is exported from the stored, edited copy; ``paper`` is the legacy
    # inline form.
    paper_id: str | None = Field(None, max_length=64)
    paper: dict | None = None


class PaperQuestionEdit(BaseModel):
    """Inline edit of one question of a saved paper (#170). Omitted fields stay as they are."""
    question: str | None = Field(None, min_length=1, max_length=5000)
    marks: int | None = Field(None, ge=1, le=50)
    answer: str | None = Field(None, max_length=5000)
    options: list[str] | None = Field(None, min_length=2, max_length=6)


class CourseCreate(BaseModel):
    course_code: str = Field(..., max_length=MAX_COURSE_CODE_LENGTH)
    course_name: str = Field(..., max_length=MAX_COURSE_NAME_LENGTH)
    description: str = Field(..., max_length=MAX_DESCRIPTION_LENGTH)
    icon: str = Field("📚", max_length=10)
    # Admin only: the faculty who owns the new course (faculty always own what they create).
    owner_email: str | None = Field(None, max_length=254)


class CourseUpdate(BaseModel):
    course_name: str | None = Field(None, max_length=MAX_COURSE_NAME_LENGTH)
    description: str | None = Field(None, max_length=MAX_DESCRIPTION_LENGTH)
    icon: str | None = Field(None, max_length=10)
    owner_email: str | None = Field(None, max_length=254)


class FlashcardRequest(BaseModel):
    course_code: str = Field(..., max_length=MAX_COURSE_CODE_LENGTH)
    # Free-text topic; ignored when ``topic_id`` names a curriculum topic.
    topic: str = Field("", max_length=MAX_TOPIC_LENGTH)
    topic_id: str | None = Field(None, max_length=MAX_TOPIC_ID_LENGTH)
    count: int = Field(5, ge=1, le=20)
    bloom_levels: list[int] | None = Field(None, min_length=1, max_length=6)


class SaveFlashcardRequest(BaseModel):
    course_code: str = Field(..., max_length=MAX_COURSE_CODE_LENGTH)
    topic: str = Field("", max_length=MAX_TOPIC_LENGTH)
    topic_id: str | None = Field(None, max_length=MAX_TOPIC_ID_LENGTH)
    cards: list[dict]


class RecordFlashcardRequest(BaseModel):
    known_count: int = Field(..., ge=0)
    total: int = Field(..., ge=1)
    results: list[bool] | None = None
    session_id: str | None = Field(None, max_length=MAX_SESSION_ID_LENGTH)


class FlashcardReviewRequest(BaseModel):
    card_index: int = Field(..., ge=0, le=200)
    rating: Literal["again", "good"]
    session_id: str | None = Field(None, max_length=MAX_SESSION_ID_LENGTH)
    latency_ms: int | None = Field(None, ge=0, le=86_400_000)
    client_ts: str | None = Field(None, max_length=40)


class StudyTimeReport(BaseModel):
    """The student was active in one course for the last `seconds`; the server caps it."""
    course_code: str = Field(..., max_length=MAX_COURSE_CODE_LENGTH)
    activity: Literal["reading", "chat", "flashcards", "quiz"]
    seconds: int = Field(..., ge=1, le=86_400)


class ChatFeedbackRequest(BaseModel):
    question: str = Field(..., max_length=MAX_QUESTION_LENGTH)
    course_code: str = Field(..., max_length=MAX_COURSE_CODE_LENGTH)
    helpful: bool


class QuizRequest(BaseModel):
    course_code: str = Field(..., max_length=MAX_COURSE_CODE_LENGTH)
    # Free-text topic; ignored when ``topic_id`` names a curriculum topic.
    topic: str = Field("", max_length=MAX_TOPIC_LENGTH)
    topic_id: str | None = Field(None, max_length=MAX_TOPIC_ID_LENGTH)
    count: int = Field(5, ge=1, le=20)
    bloom_levels: list[int] | None = Field(None, min_length=1, max_length=6)


class AdaptiveQuizRequest(BaseModel):
    course_code: str = Field(..., max_length=MAX_COURSE_CODE_LENGTH)
    count: int = Field(5, ge=1, le=20)


class AnswerQuestionRequest(BaseModel):
    quiz_id: str = Field(..., max_length=100)
    q_index: int = Field(..., ge=0, le=49)
    answer_index: int = Field(..., ge=0, le=9)
    # ms from showing the question to answering it, measured by the client; the server clamps it
    latency_ms: int | None = None
    # The version the student was looking at, for a question of a unit: `rev` as it came with the quiz.
    rev: int | None = None


class SaveQuizRequest(BaseModel):
    course_code: str = Field(..., max_length=MAX_COURSE_CODE_LENGTH)
    topic: str = Field(..., max_length=MAX_TOPIC_LENGTH)
    questions: list[dict] = Field(..., max_length=50)
    score: int = Field(0, ge=0)   # ignored: the server grades
    total: int = Field(0, ge=0)   # ignored
    bloom_levels: list[int] | None = None
    # id of the quiz_draft the answers belong to (a first attempt, or a retake started by
    # POST /quiz/saved/{id}/retake)
    quiz_id: str | None = Field(None, max_length=100)
    adaptive: bool = False


class CurriculumDraftAction(BaseModel):
    """Act on a curriculum draft (#105). ``payload`` carries faculty edits."""
    draft_id: str = Field(..., min_length=1, max_length=64)
    payload: dict | None = None
