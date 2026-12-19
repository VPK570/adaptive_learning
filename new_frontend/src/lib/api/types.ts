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
  id: number;
  email: string;
  role: string;
  name: string;
  created_at: string;
}

export interface UpdateUserRequest {
  name?: string;
}

// Course
export interface Course {
  course_code: string;
  course_name: string;
  description: string;
  icon: string;
  owner_email?: string | null;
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
  documents: { name: string }[];
  curriculum_docs?: { name: string }[];
}

// Quiz
export interface QuizQuestion {
  question: string;
  options: string[];
  // The answer key arrives only after the server grades an answer.
  correct_index?: number;
  explanation?: string;
  user_answer_index?: number;
  is_correct?: boolean;
  bloom_level?: number;
}

export interface QuizRequest {
  course_code: string;
  topic: string;
  count?: number;
  bloom_levels?: number[];
}

export interface QuizSession {
  quiz_id: string;
  status: string;
  topic: string;
  questions: QuizQuestion[];
}

export interface QuizAnswerRequest {
  question_index: number;
  selected_index: number;
  client_ts?: string;
  client_latency_ms?: number;
}

export interface QuizAnswerResult {
  question_index: number;
  selected_index: number;
  is_correct: boolean;
  correct_index: number;
  explanation: string;
  recorded: boolean;
  rewards?: RewardSummary | null;
}

export interface SaveQuizRequest {
  quiz_id: string;
}

export interface SaveQuizResponse {
  id: string;
  status: string;
  score: number;
  total: number;
  answered: number;
  first_completion: boolean;
  rewards?: RewardSummary | null;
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
}

export interface FlashcardRequest {
  course_code: string;
  topic: string;
  count?: number;
  bloom_levels?: number[];
}

export interface SaveFlashcardRequest {
  course_code: string;
  topic: string;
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
  created_at: string;
}

export interface RecordFlashcardRequest {
  known_count: number;
  total: number;
  results?: boolean[];
  session_id?: string;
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
  attempt_no?: number;
  rating: 'again' | 'good';
  session_id: string;
  rewards?: RewardSummary | null;
}

export interface RecordFlashcardResponse {
  id: string;
  times_studied: number;
  best_recall: number;
  last_recall: number;
  status: string;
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
  images?: string[];
  paragraphs?: string[];
  bullets?: { label: string; text: string }[];
  sources?: { file?: string; page?: number; source_title?: string; file_url?: string }[];
  verified?: boolean;
  verificationReason?: string;
  helpful?: boolean | null;
}

// Structured Topics (from course_topic)
export interface StructuredTopic {
  topic_name: string;
  subtopics: string[];
  prerequisites: string[];
  bloom_level: string;
  learning_objectives: string[];
  order_index: number;
}

export interface TopicCoverageItem {
  topic_name: string;
  status: 'covered' | 'missing';
  chunk_count: number;
  subtopics: string[];
  bloom_level: string;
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
}

export interface StudentCourseMap {
  course_code: string;
  overall_mastery: number;
  next: { topic_id: string; priority: number }[];
  topics: {
    topic_id: string;
    topic_name: string;
    mastery_score: number;
    bloom_level: string;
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
  difficulty_distribution?: Record<string, number>;
  sections: PaperSectionSpec[];
  top_k?: number;
  bloom_levels?: number[];
}

export interface GeneratedPaper {
  title: string;
  subtitle: string;
  durationMins: number;
  totalMarks: number;
  sections: PaperSection[];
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
}

// ── Rewards (#99) ──

export interface NewBadge {
  code: string;
  name: string;
  description: string;
  icon: string;
}

/** Returned with quiz answers/saves, flashcard reviews and chat answers. */
export interface RewardSummary {
  xp_awarded: number;
  xp_total: number;
  level: number;
  streak_days: number;
  new_badges: NewBadge[];
  duplicate: boolean;
  capped: boolean;
}

export interface BadgeInfo extends NewBadge {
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
