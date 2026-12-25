"""Is a question in other words still the same question? (#211). Pure, and strict on purpose.

A model writes the new words, so nothing it says about them counts. These checks can't understand a question,
so they only let through what can hardly have changed: every number, symbol, formula, negation, word of degree or
direction and term is still there, in the same order, and nothing new comes from the answer or from the rest
of the unit. Everything else falls back to the shared question, which is always fine.
"""
import re
from typing import Any

from app.validation import strip_invisible

MAX_LENGTH = 600
MAX_NEW_TERMS = 5

# Words that turn a question around when they come, go or swap places.
_TURNING = {
    "no", "not", "never", "none", "neither", "nor", "without", "except", "unless", "but",
    "only", "least", "most", "any", "all", "every", "each", "always", "both", "either", "sometimes", "usually",
    "more", "less", "fewer", "greater", "smaller", "larger", "bigger", "higher", "lower", "high", "low", "large", "small",
    "above", "below", "over", "under", "before", "after", "first", "last", "until", "true", "false", "correct", "incorrect",
    "right", "wrong", "left", "same", "different", "opposite", "up", "down", "open", "closed", "on", "off", "series", "parallel",
    "input", "output", "half", "double", "twice", "zero", "one", "two", "three", "four", "five", "six", "seven",
    "eight", "nine", "ten", "hundred", "thousand", "million", "must", "may", "should", "from", "into", "between", "during", "than",
}
_TURNING_STARTS = ("increas", "decreas", "revers", "forward", "backward", "maxim", "minim", "posit", "negat", "invers")
# Asking for something else.
_ASKING = {"why", "who", "how", "many", "much"}
_ASKING_ALONE = {"when", "where"}   # "what happens when ..." asks what
# Words a question can lose or gain without being about something else.
_PLAIN = set("""a an the of in to is are was were be been being it its this that these those and or as at by for with
then there their they them you your we our i my can could might shall will would do does did
done has have had what which when where who whom whose why how if so such about while also here
explain describe define name state give tell list identify choose select pick call called following statement question
answer mean means meant word words term best happens happen use used using know think say says said let lets suppose imagine
consider own simply just really""".split())
_FLIPS = ("non", "un", "in", "im", "ir", "dis", "de", "anti", "a", "semi", "sub", "super")

_NOT = re.compile(r"\b(ca|wo|sha|\w+?)n't\b")
_FORMULA = re.compile(r"\$\$.+?\$\$|\$.+?\$|\\\(.+?\\\)|\\\[.+?\\\]|`.+?`", re.DOTALL)
_EDGE = ".,;:!?'\"()[]{}…“”‘’—–"


def _plain(text: str) -> str:
    text = text.replace("’", "'").replace("cannot", "can not").replace("Cannot", "Can not")
    return _NOT.sub(lambda m: f"{ {'ca': 'can', 'wo': 'will', 'sha': 'shall'}.get(m[1], m[1]) } not", text)


def _technical(text: str) -> list[str]:
    """Numbers, symbols, units, variables and acronyms, in order: what stands for something exact."""
    found = []
    for n, token in enumerate(_FORMULA.sub(" ", text).split()):
        token = token.strip(_EDGE) or token
        parts = re.split(r"-", token)
        if (re.search(r"[^\w\s'’\-—–.,;:!?\"()\[\]{}…“”‘’]|[\d_−+]", token) or token == "-"
                or any(c.isupper() for c in token[1:]) or any(c.isalpha() and ord(c) > 127 for c in token)
                or (len(token) == 1 and token.isalpha() and token != "a" and (n or token != "A"))):
            found.append(token)
        elif len(parts) > 1 and any(len(p) == 1 for p in parts):
            found.append(token.lower())
    return found


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]+", _FORMULA.sub(" ", text).lower())


def _turning(words: list[str]) -> list[str]:
    """"Increases" and "increase" are the same one."""
    starts = ((w, next((s for s in _TURNING_STARTS if w.startswith(s)), None)) for w in words)
    return [start or w for w, start in starts if start or w in _TURNING]


def _asking(words: list[str]) -> set[str]:
    return set(words) & (_ASKING if {"what", "which"} & set(words) else _ASKING | _ASKING_ALONE)


def _stem(word: str) -> str:
    for end in ("ing", "ies", "es", "ed", "s"):
        if word.endswith(end) and len(word) - len(end) >= 4:
            return word[:-len(end)]
    return word


def _terms(words: list[str]) -> list[str]:
    return list(dict.fromkeys(_stem(w) for w in words if w not in _PLAIN and len(w) > 1))


def terms_of(item: dict[str, Any]) -> set[str]:
    """Every term in a shared item: its question, answers, explanation and quote."""
    parts = (item["question"], item.get("answer"), *(item.get("options") or []), item.get("explanation"),
             (item.get("source") or {}).get("quote"))
    return set(_terms(_words(_plain(" ".join(str(p) for p in parts if p)))))


def is_same_question(item: dict[str, Any], text: Any, unit_terms: set[str] = frozenset()) -> bool:
    """Whether `text` can stand in for the question of this shared card or quiz question. `unit_terms` are
    those of the other items: one of them turning up here would make it a question about something else."""
    if not isinstance(text, str) or not text.strip() or "\n" in text.strip() or strip_invisible(text) != text:
        return False
    old, new = _plain(item["question"].strip()), _plain(text.strip())
    if len(new) > min(MAX_LENGTH, 2 * len(old) + 80) or old.endswith("?") != new.endswith("?"):
        return False
    if re.search(r"https?:|www\.|</?[a-zA-Z]|\]\(", new):
        return False
    if _FORMULA.findall(old) != _FORMULA.findall(new) or _technical(old) != _technical(new):
        return False
    old_words, new_words = _words(old), _words(new)
    if _turning(old_words) != _turning(new_words) or _asking(old_words) != _asking(new_words):
        return False
    kept, now = _terms(old_words), _terms(new_words)
    # In the same order: "from anode to cathode" isn't "from cathode to anode".
    if [t for t in now if t in kept] != kept:
        return False
    added = set(now) - set(kept)
    if len(added) > MAX_NEW_TERMS or added & (unit_terms | terms_of(item)):
        return False
    # "linear" and "nonlinear" next to each other.
    return not any(a == f + k or k == f + a for a in added for k in kept for f in _FLIPS)
