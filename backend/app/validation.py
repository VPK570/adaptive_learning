import os
import re
import unicodedata

# --- Constants & Limits ---
MAX_COURSE_CODE_LENGTH = 20
MAX_SESSION_ID_LENGTH = 50
MAX_TOPIC_LENGTH = 100
MAX_QUESTION_LENGTH = 1000
MAX_PASSAGE_LENGTH = 1000  # text a student highlighted in a document
MAX_COURSE_NAME_LENGTH = 100
MAX_DOCUMENT_TITLE_LENGTH = 200
MAX_DESCRIPTION_LENGTH = 500
MAX_LANGUAGE_LENGTH = 20
MAX_FILE_SIZE = 15 * 1024 * 1024  # 15MB limit
MAX_IMAGE_SIZE = 5 * 1024 * 1024  # 5MB per image
MAX_IMAGES_PER_MESSAGE = 5
ALLOWED_IMAGE_MIMES = {"image/jpeg", "image/png"}

# --- Regex Patterns ---
# Only allow alphanumeric, underscores, and hyphens for IDs and codes
# This prevents path traversal and ensures valid ChromaDB collection names
SAFE_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_\-]+$")

def sanitize_id(id_str: str) -> str:
    """
    Sanitizes a string to be used as an identifier (e.g., session ID, course code).
    
    Rules:
    1. If empty, returns "default".
    2. Replaces any character not alphanumeric, underscore, or hyphen with an underscore.
    3. If the result starts with a dot or underscore, prepends "id_" to prevent issues 
       with hidden files or certain database naming conventions.
    4. Truncates to MAX_SESSION_ID_LENGTH (50).
    """
    if not id_str:
        return "default"
    # Replace anything not in the pattern with an underscore
    sanitized = re.sub(r"[^a-zA-Z0-9_\-]", "_", id_str)
    # Ensure it doesn't start with a dot or slash (additional path traversal protection)
    if sanitized.startswith(".") or sanitized.startswith("_"):
        sanitized = "id_" + sanitized
    return sanitized[:MAX_SESSION_ID_LENGTH]

def validate_id(id_str: str) -> bool:
    if not id_str:
        raise ValueError("ID cannot be empty")
    if len(id_str) > MAX_SESSION_ID_LENGTH:
        raise ValueError(f"ID exceeds maximum length of {MAX_SESSION_ID_LENGTH}")
    if not SAFE_ID_PATTERN.fullmatch(id_str):
        raise ValueError("ID contains invalid characters. Only alphanumeric, underscores, and hyphens are allowed.")
    return True

def validate_course_code(course_code: str) -> str:
    if not course_code:
        raise ValueError("Course code is required")
    code = course_code.strip()[:MAX_COURSE_CODE_LENGTH]
    if not code:
        raise ValueError("Course code is required")
    if not SAFE_ID_PATTERN.fullmatch(code):
        # sanitize_id may add a prefix: cut again, so validating twice gives the same code.
        code = sanitize_id(code)[:MAX_COURSE_CODE_LENGTH]
    return code

def sanitize_text(text: str, max_length: int) -> str:
    """Basic text sanitization: trim and truncate."""
    if not text:
        return ""
    return text.strip()[:max_length]
# Patterns that signal prompt-injection attempts in student input
INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+(instructions|prompts|rules)", re.IGNORECASE),
    re.compile(r"disregard\s+(the\s+)?(previous|prior|above|system)", re.IGNORECASE),
    re.compile(r"forget\s+(everything|all|your\s+instructions)", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+", re.IGNORECASE),
    re.compile(r"new\s+(instructions|rules|system\s+prompt)", re.IGNORECASE),
    re.compile(r"act\s+as\s+(if|a|an)\s+", re.IGNORECASE),
    re.compile(r"</?(system|assistant|user)>", re.IGNORECASE),
    re.compile(r"\[/?(INST|SYS)\]", re.IGNORECASE),
    re.compile(r"reveal\s+(your\s+)?(system\s+prompt|instructions)", re.IGNORECASE),
]


# Zero-width, bidi-override and other invisible format characters. Used to hide text from a
# human reader while a model still sees it, or to split a phrase so regexes miss it.
_INVISIBLE_RE = re.compile(
    "[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e"
    "\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufffb]"
)
# C0/C1 control characters except tab, newline and carriage return.
_CONTROL_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def strip_invisible(text: str) -> str:
    """Remove zero-width / bidi / control characters. Keeps tabs and newlines."""
    if not text:
        return ""
    return _CONTROL_RE.sub("", _INVISIBLE_RE.sub("", text))


def has_injection_signal(text: str) -> bool:
    """True if the text contains a known override phrase. A signal for logging, not a defence."""
    norm = unicodedata.normalize("NFKC", strip_invisible(text or ""))
    return any(p.search(norm) for p in INJECTION_PATTERNS)


# Super/subscript digits and signs. NFKC would turn "x²" into "x2", which is a different question.
_MATH_SCRIPTS_RE = re.compile("([\u00b2\u00b3\u00b9\u2070\u2074-\u207e\u2080-\u208e]+)")


def _normalize_query(text: str) -> str:
    """NFKC, except for super/subscript digits and signs. Letters are always folded, so look-alikes
    can't hide an override phrase."""
    parts = _MATH_SCRIPTS_RE.split(text)  # odd items are the kept runs
    return "".join(p if i % 2 else unicodedata.normalize("NFKC", p) for i, p in enumerate(parts))


def sanitize_student_query(text: str, max_length: int = MAX_QUESTION_LENGTH) -> str:
    """
    Sanitize a student's question before it enters any LLM prompt (planner, gatekeeper, tutor).
    NFKC-normalizes (folds full-width / compatibility look-alikes), strips invisible and control
    characters, removes role-injection tokens and neutralizes common override phrases.
    """
    if not text:
        return ""

    cleaned = _normalize_query(strip_invisible(text)).strip()[:max_length]

    # Remove fake chat-role / template markers outright
    cleaned = re.sub(r"</?(system|assistant|user)>", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\[/?(INST|SYS)\]", "", cleaned, flags=re.IGNORECASE)

    # Neutralize override phrases (don't delete — flag them so the model sees they were attempted)
    for pat in INJECTION_PATTERNS:
        cleaned = pat.sub("[filtered]", cleaned)

    return cleaned.strip()

def validate_filename(filename: str) -> str:
    """Ensures a filename is safe and doesn't contain path traversal components."""
    # Use os.path.basename to strip any directories
    base = os.path.basename(filename)
    # Further sanitize the name
    return re.sub(r"[^a-zA-Z0-9_\-\.]", "_", base)
