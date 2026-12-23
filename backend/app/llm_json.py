"""Parse JSON returned by LLM providers.

Handles what models actually send: markdown code fences (including fences around JSON whose own
strings contain code fences), a sentence before or after the JSON, raw newlines inside strings, and
LaTeX written with single backslashes (``\\frac`` is a form feed + "rac" to a JSON parser, ``\\(``
is an error).
"""

import json
import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

_FENCE_RE = re.compile(r"^```[\w-]*[ \t]*\n?(.*?)\n?[ \t]*(?:```)?$", re.DOTALL)
# LaTeX commands that start with a letter JSON also uses as an escape. \b and \f never occur in
# real text, so any word after them is a command; for \n, \r and \t only unmistakable commands.
_LATEX = (
    r"[bf][a-zA-Z]+|"
    r"(?:nabla|neq|neg|notin|ngeq|nleq|nearrow|"
    r"rho|right|rightarrow|rightleftharpoons|rangle|rceil|rfloor|rm|"
    r"tan|tanh|tau|text|textbf|textit|textrm|tfrac|theta|therefore|tilde|times|to|top|triangle)(?![a-zA-Z])"
)
_ESCAPE_RE = re.compile(rf'\\(?:(?P<latex>{_LATEX})|(?P<ok>u[0-9a-fA-F]{{4}}|["\\/bfnrt])|)')


def _fix_escapes(s: str) -> str:
    def sub(m: re.Match) -> str:
        return m.group(0) if m.group("ok") else "\\" + m.group(0)
    return _ESCAPE_RE.sub(sub, s)


def _loads(s: str) -> Any:
    return json.loads(_fix_escapes(s), strict=False)


def _embedded(s: str) -> Any:
    """The one JSON value surrounded by prose. Ambiguous text (several bracketed parts, or a
    truncated outer value with a complete inner one) is an error, never a guess."""
    m = re.search(r"[\[{]", s)
    if m is None:
        raise ValueError("no JSON value in response")
    fixed = _fix_escapes(s[m.start():])
    value, end = json.JSONDecoder(strict=False).raw_decode(fixed)
    if re.search(r"[\[{]", fixed[end:]):
        raise ValueError("more than one JSON value in response")
    return value


def safe_json_parse(response_str: str, exact: bool = False):
    """The parsed value, or None. With ``exact`` the reply must be nothing but JSON (optionally
    fenced): use it where a chatty reply should count as a failure."""
    if not response_str:
        return None
    try:
        text = response_str.strip()
        if text.startswith("```"):
            text = _FENCE_RE.sub(r"\1", text).strip()
        try:
            return _loads(text)
        except ValueError:
            if exact:
                raise
            return _embedded(text)
    except Exception as e:
        logger.error("Error parsing JSON: %s. Response: %.300r", e, response_str)
        return None
