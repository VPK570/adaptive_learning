// Auth
export interface LoginResponse {
  access_token: string;
  token_type: string;
  role: string;
  name?: string;
}

export interface RegisterResponse {
  access_token: string;
  token_type: string;
  role: string;
}

// User
export interface User {
  id: string;
  email: string;
  role: string;
  name: string;
  created_at: string;
  // Collaboration profile
  skills?: string[];
  github_username?: string | null;
  reg_no?: string | null;
  bio?: string | null;
}

export interface UpdateUserRequest {
  name?: string;
  /** Omit a field to keep it; send "" to clear a text field. */
  skills?: string[];
  github_username?: string;
  reg_no?: string;
  bio?: string;
}

// Course
export interface Course {
  course_code: string;
  course_name: string;
  description: string;
  icon: string;
  owner_email?: string | null;
  /** The faculty's name; null when the course has no faculty. */
  owner_name?: string | null;
  doc_count?: number;
  chunk_count?: number;
  created_at?: string;
  documents?: { name: string; file_url?: string; file_size?: number; doc_type?: string }[];
  student_count?: number;
  total_queries?: number;
}

export interface CourseCreate {
  course_code: string;
  course_name: string;
  description: string;
  icon?: string;
  /** Admin only: the faculty who will own the course. */
  owner_email?: string;
}

export interface CourseUpdate {
  course_name?: string;
  description?: string;
  icon?: string;
  owner_email?: string;
}

export interface CourseStats {
  course_code?: string;
  total_chunks: number;
  text_chunks?: number;
  image_chunks?: number;
  topics?: { topic: string; chunks: number }[];
  documents: DocumentInfo[];
  curriculum_docs?: { name: string; flagged?: boolean }[];
}

export interface DocumentFlagReason {
  page: number | null;
  pattern: string;
  excerpt: string;
}

/** Per-file topic coverage computed at ingest (#167); stored on the document row. */
export interface TopicAnalysis {
  topics: { topic_name: string; chunk_count: number; coverage_pct: number; page_min: number | null; page_max: number | null; depth: string }[];
  module_coverage: { module: string; topics_total: number; topics_covered: number; coverage_pct: number }[];
  extra_topics: { name: string; page_range: number[]; description: string }[];
  total_chunks: number;
  uncategorized_chunks: number;
}

export interface DocumentInfo {
  name: string;
  file_url?: string;
  file_size?: number;
  doc_type?: string;
  /** Topic coverage from ingest; null for documents ingested before it was stored. */
  topic_analysis?: TopicAnalysis | null;
  /** Topic the faculty tagged this file with ('' = auto-detected). */
  topic?: string;
  topic_id?: string;
  created_at?: string | null;
  /** Instruction-like text was found at ingest; the document is still used. */
  flagged?: boolean;
  flag_reasons?: DocumentFlagReason[];
}

export type ScopeLabel = 'in_scope' | 'on_subject_unsupported' | 'off_subject';

export interface GuardrailLogEntry {
  student: string;
  question: string;
  response_preview?: string;
  scope: ScopeLabel | null;
  layer: string | null;
  reason?: string | null;
  timestamp: string | null;
}

export interface GuardrailLog {
  course_code: string;
  entries: GuardrailLogEntry[];
  per_student: { student: string; off_subject: number }[];
}

export type StudyActivity = 'reading' | 'chat' | 'flashcards' | 'quiz';

/** Active study time per course, most studied first. */
export interface StudyTime {
  /** First UTC day counted (YYYY-MM-DD); null when all time was asked for and there is none. */
  since: string | null;
  courses: { course_code: string; course_name: string; seconds: number; activities: Record<StudyActivity, number> }[];
}

/** Where in the notes a card or question came from. */
export interface NoteSource {
  /** Changes when the file is uploaded again; `document` (its title) doesn't. */
  document_id: string;
  document: string;
  page: number;
  /** Only when it was found word for word in the notes. */
  quote?: string;
}

// Quiz
export interface QuizQuestion {
  question: string;
  options: string[];
  /** Absent until the question is answered (POST /quiz/answer) or the quiz is saved. */
  correct_index?: number;
  explanation?: string;
  user_answer_index?: number;
  is_correct?: boolean;
  bloom_level?: number;
  /** Its place in the quiz as the server keeps it. Not the place in this list: questions can be taken out. */
  q_index?: number;
  /** For a question of a unit: the shared question this is a copy of, and its version (#209). */
  item_id?: string;
  rev?: number;
  /** Absent until the question is answered, and on quizzes made before it was recorded. */
  source?: NoteSource | null;
  /** Time on the question in ms (from showing it to answering), as recorded by the server. */
  latency_ms?: number | null;
}

export interface GeneratedQuiz {
  /** Id of the stored draft; absent if the server could not store it (the quiz then cannot be resumed). */
  quiz_id?: string | null;
  topic: string;
  adaptive: boolean;
  reason?: string;
  bloom_levels?: number[];
  questions: QuizQuestion[];
}

export interface AnswerResult {
  q_index: number;
  user_answer_index: number;
  is_correct: boolean;
  correct_index: number;
  explanation: string;
  source: NoteSource | null;
}

export interface SaveQuizResponse {
  id: string | null;
  status: string;
  score: number;
  total: number;
  questions: QuizQuestion[];
  /** Mean time per answered question in ms; null when no times were recorded. */
  avg_latency_ms?: number | null;
  rewards?: RewardSummary | null;
  /** Only for the quiz that can skip a unit (#207): did it, and how many right answers that takes. */
  skip?: SkipResult | null;
  step_reward?: StepReward | null;
}

export interface SkipResult { passed: boolean; needed: number }

/** A quiz that was handed in, to look at again. */
export interface QuizResult extends Omit<SaveQuizResponse, 'status' | 'rewards' | 'step_reward'> {
  id: string;
  course_code: string;
  topic: string;
  bloom_levels: number[];
}

export interface ReviewTopic {
  topic: string;
  mastery: number;
  overdue_days: number;
  bloom_level: number;
}

export interface PracticeRecommendation {
  topic: string | null;
  reason: string;
  bloom_levels: number[];
  mastery: number;
  frontier_bloom: number;
}

export interface ReviewQueue {
  due: ReviewTopic[];
  recommended: PracticeRecommendation;
}

/** One step of the study plan, with the server's reason in words. */
export interface PlanItem {
  type: 'review' | 'learn' | 'level' | 'mistakes';
  topic: string;
  reason: string;
  action: 'quiz' | 'flashcards' | 'chat';
  bloom_levels: number[];
  mastery: number;
  /** Only on reviews. */
  overdue_days?: number;
}

export interface StudyPlan {
  course_code: string;
  items: PlanItem[];
}

export interface QuizRequest {
  course_code: string;
  /** Free-text topic (or the picked topic's name); the backend uses `topic_id` when given. */
  topic: string;
  /** Curriculum topic id from the picker (#166). */
  topic_id?: string;
  count?: number;
  bloom_levels?: number[];
}

export interface SaveQuizRequest {
  course_code: string;
  topic: string;
  questions: QuizQuestion[];
  score?: number;
  total?: number;
  bloom_levels?: number[];
  quiz_id?: string | null;
  adaptive?: boolean;
}

export interface SavedQuiz {
  id: string;
  course_code: string;
  topic: string;
  score: number;
  total: number;
  questions?: QuizQuestion[];
  bloom_levels?: number[];
  created_at: string;
}

// Flashcard
export interface Flashcard {
  question: string;
  answer: string;
  bloom_level?: number;
  source?: NoteSource;
}

export interface FlashcardRequest {
  course_code: string;
  /** Free-text topic (or the picked topic's name); the backend uses `topic_id` when given. */
  topic: string;
  /** Curriculum topic id from the picker (#166). */
  topic_id?: string;
  count?: number;
  bloom_levels?: number[];
}

export interface SaveFlashcardRequest {
  course_code: string;
  /** Free-text topic (or the picked topic's name); the backend uses `topic_id` when given. */
  topic: string;
  /** Curriculum topic id from the picker (#166). */
  topic_id?: string;
  cards: Flashcard[];
}

export interface SavedFlashcardSet {
  id: string;
  course_code: string;
  topic: string;
  cards?: Flashcard[];
  times_studied?: number;
  best_recall?: number | null;
  last_recall?: number | null;
  /** Latest card review of the set; set even when a study session was left unfinished. */
  last_studied_at?: string | null;
  created_at: string;
}

export interface RecordFlashcardRequest {
  known_count: number;
  total: number;
  results?: boolean[];
  session_id?: string;
}

export interface RecordFlashcardResponse {
  id: string;
  times_studied: number;
  best_recall: number;
  last_recall: number;
  status: string;
  rewards?: RewardSummary | null;
}

export interface FlashcardReviewRequest {
  card_index: number;
  rating: 'again' | 'good';
  session_id?: string;
  latency_ms?: number;
  client_ts?: string;
}

export interface FlashcardReviewResponse {
  card_index: number;
  recorded: boolean;
  rating: 'again' | 'good';
  session_id: string;
  rewards?: RewardSummary | null;
}

export interface ChatFeedbackRequest {
  question: string;
  course_code: string;
  helpful: boolean;
}

// Chat
export interface QueryRequest {
  question: string;
  course_code: string;
  session_id?: string;
  top_k?: number;
  language?: string;
  mastery?: number | null;
  bloom_level?: number | null;
  image_ids?: string[];
  source_titles?: string[];
  topics?: string[];
  passage?: Passage;
}

/** Text a student highlighted in a document, which a question is about. */
export interface Passage {
  text: string;
  document: string;
  page: number;
}

/** Left, top, width and height as fractions of the page. */
export type PageRect = [number, number, number, number];

export interface Highlight extends Passage {
  id: string;
  rects: PageRect[];
}

/** A roadmap unit, with what to read in it. */
export interface Unit {
  id: string;
  title: string;
  module_no: number;
  pages: { document: string; file_url: string; first: number; last: number }[];
  /** The student has pressed "Done reading". */
  read: boolean;
}

export interface PageRange { document: string; first: number; last: number }

/** A unit as faculty save it; a new one has no id yet. */
export interface UnitEdit { id: string | null; title: string; topics: string[]; pages: PageRange[] }

export interface FacultyUnit extends UnitEdit {
  id: string;
  status: 'draft' | 'published';
  /** How many students have finished a step of it. */
  started: number;
  /** `missing`: the document is no longer in the notes. */
  pages: (PageRange & { missing: boolean })[];
  content: ContentState;
}

/** The cards and quiz of a unit. `outdated`: its topics or pages were changed after they were made. */
export interface ContentState { status: 'none' | 'making' | 'ready' | 'failed'; error: string | null; outdated: boolean }

interface UnitItem { id: string; topic: string; question: string; source: NoteSource; edited: boolean }
export interface UnitCard extends UnitItem { answer: string; round: number }
export interface UnitQuestion extends UnitItem {
  options: string[];
  correct_index: number;
  explanation: string;
  difficulty: 'easy' | 'medium' | 'hard';
}
export interface UnitContent extends ContentState { cards: UnitCard[]; questions: UnitQuestion[] }
/** A card has an answer, a question the rest. */
export interface UnitItemEdit { question: string; answer?: string; options?: string[]; correct_index?: number; explanation?: string }

export type TestQuestionType = 'mcq' | 'short_answer' | 'long_answer';
export interface MarkingPoint { text: string; marks: number }

/** The test at the end of a module (#212), for faculty. `missing`: units nothing is asked about; `outdated`: units changed since. */
export interface TestState {
  status: 'none' | 'making' | 'ready' | 'failed';
  error: string | null;
  published: boolean;
  /** A student has started: only corrections are left. */
  locked: boolean;
  missing: string[];
  outdated: boolean;
  questions: number;
  marks: number;
  /** Open requests to look at marks again. Only in the overview of the units. */
  rechecks?: number;
}
export interface TestQuestion {
  id: string;
  type: TestQuestionType;
  marks: number;
  question: string;
  /** The model answer, or why the option is correct. */
  answer: string;
  topic: string;
  unit: string | null;
  source: NoteSource;
  options: string[] | null;
  correct_index: number | null;
  points: MarkingPoint[] | null;
  difficulty: 'easy' | 'medium' | 'hard';
  edited: boolean;
  cancelled: boolean;
}
export interface TestPaper extends TestState { module_no: number; title: string; units: number; items: TestQuestion[] }
export interface TestQuestionEdit { question: string; answer: string; options: string[] | null; correct_index: number | null; points: MarkingPoint[] | null }

/** An answer as the student has it now. */
export interface TestAnswer { text: string; choice: number | null; flagged: boolean }
/** `rev`: the version on the server. */
export type SavedAnswer = TestAnswer & { rev: number };
/** An answer to save. See lib/answerSaver.ts. */
export type AnswerEdit = TestAnswer & { question_id: string; base_rev: number; writer: string; seq: number; ms: number };
/** Per question: its version now, and what is stored instead if another tab has saved something newer. */
export type SavedAnswers = Record<string, { rev: number; newer?: SavedAnswer }>;

/** `making`: there is nothing to take yet. `ready`: the report card is. */
export type TestProgress = 'locked' | 'making' | 'open' | 'in_progress' | 'marking' | 'ready';
/** The module test for a student (#213), on the roadmap. */
export interface StudentTestState {
  state: TestProgress;
  /** What still has to be done before it opens. */
  units_left: { id: string; title: string }[];
  questions: number;
  marks: number;
  /** Written answers without marks. When it is ready: the ones that couldn’t be marked yet. */
  unmarked: number;
  /** Marks so far, once the report card is ready. */
  score: number | null;
  submitted_at: string | null;
}
export interface StudentTest extends StudentTestState {
  module_no: number;
  title: string;
  /** Once it is open: how many questions of each kind. */
  kinds?: Partial<Record<TestQuestionType, number>>;
  /** Only while it is being taken. */
  script_id?: string;
  items?: { id: string; type: TestQuestionType; marks: number; question: string; options: string[] | null }[];
  answers?: Record<string, SavedAnswer>;
}

export type TestResult = 'right' | 'partly' | 'wrong' | 'unmarked' | 'cancelled';
/** A question of a test that was handed in (#216). */
export interface ScriptItem {
  id: string;
  number: number;
  type: TestQuestionType;
  question: string;
  topic: string;
  difficulty: 'easy' | 'medium' | 'hard';
  result: TestResult;
  /** null while it isn’t marked, or when it is cancelled. */
  marks: number | null;
  of: number;
  blank: boolean;
  text: string;
  choice: number | null;
  options: string[] | null;
  correct_index: number | null;
  /** `given`: null while it isn’t marked. `evidence`: the words of the answer the marks are for, parts joined by " … ". */
  points: { text: string; marks: number; given: number | null; evidence: string | null }[] | null;
  /** The model answer, or why the option is correct. */
  answer: string;
  source: NoteSource;
  ms: number;
  /** Compared with the student’s own average (#215). */
  pace: 'slow' | 'quick' | null;
  /** The student’s one request to look at the marks again (#218). */
  recheck: { status: 'open' | 'answered'; reason: string | null } | null;
  can_recheck: boolean;
  /** Decisions of faculty, oldest first. `before`: null when it had no marks yet. `by`: only for faculty. */
  changes: { before: number | null; after: number; note: string | null; at: string; by?: string }[];
}
export interface ScriptReport {
  script_id: string;
  submitted_at: string;
  marks: number;
  total: number;
  /** Answers that couldn’t be marked yet, and what they are worth. Part of `total`. */
  unmarked: number;
  unmarked_marks: number;
  counts: { right: number; partly: number; wrong: number };
  topics: { topic: string; marks: number; of: number; level: 'strong' | 'fair' | 'weak' }[];
  items: ScriptItem[];
}
/** A script as its faculty read it, with the student’s name (#217). */
export interface FacultyScript extends ScriptReport { script: string; name: string; email: string }
export interface ScriptRow {
  script: string;
  name: string;
  email: string;
  started_at: string;
  submitted_at: string | null;
  /** null until it is handed in. */
  marks: number | null;
  total: number;
  /** Written answers without marks. */
  unmarked: number;
  rechecks: number;
}
export interface ScriptList {
  scripts: ScriptRow[];
  rechecks: { script: string; name: string; number: number; reason: string | null; asked_at: string }[];
}
/** The student’s report card, or how far marking is: `marked` of `written` answers. */
export type TestReport = { module_no: number; title: string } & (
  | { state: 'marking'; written: number; marked: number }
  | ({ state: 'ready' } & ScriptReport));

export type ReportReason = 'wrong_answer' | 'ambiguous' | 'unclear' | 'not_in_notes' | 'typo' | 'other';
/** What students reported about a card or question (#209). Nothing in it says who they are. */
export interface ReportedItem {
  item: UnitCard | UnitQuestion;
  unit: { id: string; title: string };
  reports: number;
  reasons: { reason: ReportReason; count: number }[];
  notes: string[];
  /** Other words in which some students read the question. */
  wordings: string[];
}

/** A student's flashcard rounds in a unit. A lap is a round, or its wrong cards once more. */
export interface UnitCardsRun {
  status: 'ready';
  unit: { id: string; title: string };
  lap: number;
  round: 1 | 2;
  redo: boolean;
  cards: RoundCard[];
  /** Known or not, for the cards rated so far. */
  results: boolean[];
  /** Cards to redo, once the lap is over. */
  wrong: number;
  /** What round 2 will have, when it is next. */
  round_2: { wrong: number; new: number } | null;
  /** Both rounds are over and the quiz is open. */
  finished: boolean;
  step_reward?: StepReward | null;
  /** Once finished. A redo doesn't change it. */
  scoreboard: Scoreboard | null;
}
export interface RoundCard {
  /** The shared card this is a copy of, and its version (#209). */
  item_id: string;
  rev: number;
  question: string;
  answer: string;
  /** Title of the earlier unit this old mistake is from (#208). */
  from_unit: string | null;
  /** Only once the card is rated. */
  source: NoteSource | null;
}
export interface ScoredCard extends Omit<RoundCard, 'item_id' | 'rev'> {
  topic: string;
  /** Known in round 1 and in round 2; null when the card wasn't in it. */
  rounds: (boolean | null)[];
  result: 'right' | 'corrected' | 'wrong';
  /** Still wrong after round 2, but right when the student went over it again. */
  redone: boolean;
  /** Faculty have taken it out since (#209). */
  gone?: boolean;
}
export interface Scoreboard { cards: ScoredCard[]; ms: number }
export type UnitCards = UnitCardsRun | { status: 'making' | 'failed'; unit: { id: string; title: string } };

export interface UnitModule {
  module_no: number;
  title: string;
  units: FacultyUnit[];
  topics_not_in_a_unit: string[];
  topics_without_notes: string[];
  test: TestState;
}

export interface CourseUnits {
  modules: UnitModule[];
  /** Where each topic is in the notes. */
  topic_pages: Record<string, PageRange[]>;
  documents: { name: string; file_url: string }[];
}

export type ExamName = 'CAT1' | 'CAT2' | 'FAT';
export interface Exam { name: ExamName; modules: number[]; confirmed: boolean }
export interface Exams { modules: { module_no: number; title: string }[]; exams: Exam[] }

export type Step = 'read' | 'flashcards' | 'quiz';
export interface RoadmapUnit {
  id: string;
  title: string;
  topics: string[];
  /** A skipped step counts as finished, but can still be done. */
  steps: Record<Step, 'done' | 'skipped' | 'open' | 'locked'>;
  /** Skipped and not studied since. */
  skipped?: boolean;
  /** The one try at skipping the unit (#207): still there, or its quiz is waiting to be finished. */
  skip?: 'open' | 'started' | null;
  /** When the student last finished something in it. */
  last_at?: string | null;
}
export interface RoadmapModule { module_no: number; title: string; percent: number; units: RoadmapUnit[]; /** null without units. */ test?: StudentTestState | null }
/** The modules of an exam that isn't confirmed are empty. */
export interface Roadmap {
  modules: RoadmapModule[];
  exams: Exam[];
  /** The student's XP and streak in this course. */
  rewards?: { xp_total: number; streak_days: number; active_today: boolean };
  /** Only right after "Done reading". */
  step_reward?: StepReward | null;
}

export interface ChatSession {
  session_id: string;
  title: string;
  created_at?: string | null;
  updated_at?: string | null;
  message_count: number;
}

export interface ChatMessage {
  id: string | number;
  role: 'user' | 'assistant';
  text?: string;
  thinkingText?: string;
  content?: string;
  /** Signed, short-lived image URLs to render (never raw image ids). */
  images?: string[];
  /** Server-signed URLs for a user message's images (chat history). */
  image_urls?: string[];
  paragraphs?: string[];
  bullets?: { label: string; text: string }[];
  sources?: { file?: string; page?: number; source_title?: string; file_url?: string }[];
  verified?: boolean;
  verificationReason?: string;
  redacted?: boolean;
  helpful?: boolean | null;
  /** Chat history (#165): what the answer showed live, stored with the assistant message. */
  verification_reason?: string | null;
  /** The student pressed Stop; this is the partial answer. */
  stopped?: boolean;
}

// Structured Topics (from course_topic)
export interface StructuredTopic {
  /** course_topic record id; what topic pickers send as `topic_id` (#166). */
  id?: string;
  topic_name: string;
  subtopics: string[];
  prerequisites: string[];
  learning_objectives: string[];
  order_index: number;
  module_no: number | null;
  source_quote?: string;
}

export interface TopicCoverageItem {
  topic_name: string;
  status: 'covered' | 'missing';
  chunk_count: number;
  subtopics: string[];
  module_no: number | null;
}

// Curriculum (#105): modules -> topics, course outcomes mapped to modules/topics
export interface CurriculumModule {
  module_no: number | null;
  title: string;
  hours: number | null;
  assessable: boolean;
  topics: StructuredTopic[];
}

export interface CourseOutcome {
  co_no: number;
  text: string;
  module_nos: number[];
  topic_names: string[];
}

export interface CourseCurriculum {
  course_code: string;
  has_curriculum: boolean;
  modules: CurriculumModule[];
  outcomes: CourseOutcome[];
}

export interface DraftTopic {
  topic_name: string;
  subtopics: string[];
  prerequisites: string[];
  source_quote: string;
  method?: string;
}

export interface DraftModule {
  module_no: number;
  title: string;
  hours: number | null;
  assessable: boolean;
  source_text?: string;
  topics: DraftTopic[];
}

export interface DraftOutcome extends CourseOutcome {
  evidence?: {
    modules: { module_no: number; score: number }[];
    topics: { topic_name: string; score: number }[];
  };
}

export interface CurriculumDraftPayload {
  method: 'rules' | 'llm_fallback';
  course: { course_code?: string; course_title?: string; prerequisite?: string };
  objectives: string[];
  outcomes: DraftOutcome[];
  modules: DraftModule[];
  text_books: string[];
  reference_books: string[];
  experiments: { no: number; text: string; hours: number | null }[];
  total_lecture_hours: number | null;
  total_lab_hours: number | null;
  co_mapping_method?: string;
  warnings: string[];
  [key: string]: unknown;
}

export interface CurriculumDraft {
  draft_id: string;
  course_code: string;
  doc_title: string;
  status: string;
  method: 'rules' | 'llm_fallback';
  created_at: string;
  payload: CurriculumDraftPayload;
}

// Student stats (WS1)
export interface StudentCourseStat {
  course_code: string;
  overall_mastery: number;
  quizzes_taken: number;
}

export interface StudentStats {
  courses: StudentCourseStat[];
  total_quizzes: number;
  current_streak: number;
  active_days: number;
  /** The last 12 weeks' days (UTC) with any studying, oldest first. */
  activity: { day: string; asked: number; answered: number }[];
}

/** Averages over the class; topics practised by fewer than `min_students` are only counted. */
export interface ClassMastery {
  course_code: string;
  students: number;
  /** Null when it is one or two students. */
  practising: number | null;
  min_students: number;
  topics: { topic: string; module_no: number | null; students: number; mastery: number }[];
  hidden_topics: number;
  bloom_mastery: Record<number, number>;
}

export interface StudentCourseMap {
  course_code: string;
  overall_mastery: number;
  next: { topic_id: string; priority: number }[];
  topics: {
    topic_id: string;
    topic_name: string;
    mastery_score: number;
    module_no: number | null;
    prerequisites: string[];
    status: 'mastered' | 'in_progress' | 'not_started';
    attempts: number;
  }[];
}

// Analytics
export interface Analytics {
  total_queries?: number;
  top_questions?: { question: string; count: number }[];
  questions_per_day?: Record<string, number>;
  weak_topics?: string[];
  suggested_revision?: string[];
  topic_coverage?: TopicCoverageItem[];
  bloom_mastery?: Record<number, number>;
  feedback?: {
    total: number;
    helpful: number;
    percent: number | null;
    by_topic: { topic: string; total: number; helpful: number; percent: number }[];
  };
  recent_questions?: { id: string; course_code: string; question: string; timestamp: string | null; out_of_scope: boolean }[];
}

// Paper
export interface PaperSectionSpec {
  name: string;
  question_type: 'mcq' | 'short_answer' | 'long_answer';
  count: number;
  marks_per_question: number;
}

export interface PaperRequest {
  course_code: string;
  total_marks?: number;
  duration_mins?: number;
  difficulty?: string;
  topics?: string[];
  topic_distribution?: Record<string, number>;
  /** Curriculum topic ids; resolved server-side (400 if not this course's). */
  topic_ids?: string[];
  /** Marks per curriculum topic id. */
  topic_id_distribution?: Record<string, number>;
  difficulty_distribution?: Record<string, number>;
  sections: PaperSectionSpec[];
  top_k?: number;
  bloom_levels?: number[];
}

export interface GeneratedPaper {
  /** Id of the saved copy (#170); edits and export go through it. */
  id?: string;
  courseCode?: string;
  title: string;
  subtitle: string;
  durationMins: number;
  totalMarks: number;
  sections: PaperSection[];
}

/** A saved paper in the per-course list (#170). */
export interface SavedPaperSummary {
  paper_id: string;
  course_code: string;
  title: string;
  total_marks: number;
  duration_mins: number;
  question_count: number;
  created_at: string | null;
  updated_at: string | null;
}

/** Fields of one question that can be hand-edited in the preview. */
export interface PaperQuestionEdit {
  question?: string;
  marks?: number;
  answer?: string;
}

export interface PaperSection {
  label: string;
  instructions: string;
  questions: PaperQuestion[];
}

export interface PaperQuestion {
  number: number;
  text: string;
  marks: number;
  bloom: string[];
  options?: string[];
  answer?: string;
  topic?: string;
}

// ── Rewards (#99) ──

export interface NewBadge {
  code: string;
  name: string;
  description: string;
  icon: string;
}

/** Returned with quiz saves, flashcard reviews and tutor answers. */
export interface RewardSummary {
  xp_awarded: number;
  xp_total: number;
  level: number;
  streak_days: number;
  new_badges: NewBadge[];
  duplicate: boolean;
  capped: boolean;
}

// Revision (#219, #220)

type RevisionKind = 'card' | 'mcq' | 'written';
/** The worst that happened to a question. */
export type RevisionWhy = 'wrong' | 'partly' | 'slow';

export interface RevisionModule {
  module_no: number;
  title: string;
  /** What is left to do before it opens, or null when it is open. */
  locked: string | null;
  /** The first unit that isn't finished. */
  unit_left: string | null;
  test: TestProgress;
  to_correct: number;
  corrected: number;
}

export interface RevisionSubject {
  course_code: string;
  course_name: string;
  icon?: string | null;
  modules: RevisionModule[];
}

export interface RevisionItem {
  key: string;
  kind: RevisionKind;
  question: string;
  topic: string;
  source: NoteSource | null;
  why: RevisionWhy;
  corrected: boolean;
  missed: { where: 'flashcards' | 'quiz' | 'test' | 'revision'; times: number }[];
  /** What the student answered the last time it went wrong. */
  said: string | null;
  marks: { got: number; of: number } | null;
  slow_ms: number | null;
  /** Only once it is corrected. */
  answer: string | null;
}

export interface ModuleRevision {
  module_no: number;
  title: string;
  /** Answers of the test that have no marks yet. */
  unmarked: number;
  items: RevisionItem[];
  /** A round of practice that can be gone on with. */
  round: { left: number; total: number } | null;
}

export type PracticeItem =
  | { position: number; state: 'gone'; result: 'right' | 'partly' | 'wrong' }
  | ({
    position: number;
    key: string;
    kind: RevisionKind;
    question: string;
    /** Sent back with the answer, so that a question faculty just changed isn't answered in its old version. */
    version: string;
    why: RevisionWhy;
    options: string[] | null;
    marks: number | null;
  } & ({ state: 'open' } | {
    /** answered: the student still has to say how it went. */
    state: 'answered' | 'done';
    choice: number | null;
    text: string;
    result: 'right' | 'partly' | 'wrong' | null;
    /** Not when it was right but slow again. */
    corrected: boolean;
    topic: string;
    source: NoteSource | null;
    correct_index: number | null;
    /** The explanation of a multiple-choice question, else the model answer. */
    answer: string;
    points: { text: string; marks: number; made: boolean | null }[] | null;
  }));

export interface PracticeRound {
  round: number;
  left: number;
  items: PracticeItem[];
}

export interface RevisionNotes {
  status: 'none' | 'making' | 'ready' | 'failed';
  error: string | null;
  made_at: string | null;
  new_mistakes: number;
  /** The last ones that were made, also while new ones are being written. */
  notes: {
    /** Nothing went wrong: a summary of the module, by unit. */
    summary: boolean;
    sections: { title: string; paragraphs: { text: string; source: NoteSource }[]; pages: NoteSource[] }[];
  } | null;
}

/** A subject on the home screen (#221). */
export interface SubjectGoal {
  course_code: string;
  course_name: string;
  icon?: string | null;
  owner_name: string | null;
  /** The module the student is in. Null: no roadmap yet. `percent` is the one on the roadmap. */
  goal: {
    module_no: number;
    title: string;
    percent: number;
    /** waiting: the test isn't published yet. done: every module is finished. */
    state: 'units' | 'test' | 'waiting' | 'done';
    next_unit: string | null;
    modules: number;
    modules_done: number;
  } | null;
}

/** What finishing a step of the roadmap earned (#210). Only in the answer that finished it. */
export interface StepReward extends RewardSummary { step: Step | 'module_test' }

export interface BadgeInfo extends NewBadge {
  /** Only on badges earned step by step, and not earned yet. */
  progress: { current: number; target: number } | null;
  earned: boolean;
  earned_at: string | null;
}

export interface RewardEventItem {
  kind: string;
  points: number;
  source_type: string;
  created_at: string;
}

export interface RewardsMe {
  course_code: string;
  xp_total: number;
  level: number;
  xp_into_level: number;
  xp_for_next_level: number;
  progress: number;
  streak_days: number;
  best_streak: number;
  active_today: boolean;
  xp_today: number;
  daily_cap: number;
  badges: BadgeInfo[];
  badges_total: number;
  recent_events: RewardEventItem[];
}

/** No email or user id: the leaderboard only ever carries a display name. */
export interface LeaderboardEntry {
  rank: number;
  display_name: string;
  xp: number;
  is_me: boolean;
}

export interface Leaderboard {
  course_code: string;
  period: 'week' | 'all';
  week_start: string | null;
  entries: LeaderboardEntry[];
  me: LeaderboardEntry | null;
  participants: number;
}
