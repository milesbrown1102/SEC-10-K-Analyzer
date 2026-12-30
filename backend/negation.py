# backend/negation.py
"""
Negation handling for keyword signals.

Keyword detectors read "We have not experienced any shortage of GPUs" as a
shortage, and "there was no material weakness" as an accounting red flag.
A match is treated as negated when a negating word appears shortly before
it in the same clause: "no", "not", "n't", "never", "without", "neither",
"nor", "none", "absence of", "free of", "do not anticipate/expect/believe".

Deliberately simple and conservative: it only removes matches, never adds
them, and a clause break ("but", "however", ";", ",") ends the negation's
reach, so "we have no backlog, but supply is constrained" still counts the
constraint. Hypotheticals ("could be constrained") are not negations: they
are stated risks and still count.
"""

import re
from typing import List, Pattern

NEGATOR = re.compile(
    r"\b(?:no|not|never|without|neither|nor|none|cannot|absence\s+of|free\s+of|"
    r"do\s+not|does\s+not|did\s+not|have\s+not|has\s+not|had\s+not|is\s+not|are\s+not|"
    r"was\s+not|were\s+not|unlikely)\b|n't\b",
    re.IGNORECASE,
)
# A negation doesn't carry past a clause boundary.
CLAUSE_BREAK = re.compile(r"[;:,]|\b(?:but|however|although|though|while|except)\b", re.IGNORECASE)
WINDOW = 60  # characters before the match that can negate it


def is_negated(sentence: str, start: int) -> bool:
    """Pure function: is the match starting at `start` negated within its clause?"""
    before = sentence[max(0, start - WINDOW):start]
    breaks = list(CLAUSE_BREAK.finditer(before))
    if breaks:
        before = before[breaks[-1].end():]
    return bool(NEGATOR.search(before))


def affirmed(pattern: Pattern, sentence: str) -> List[re.Match]:
    """Matches of `pattern` in `sentence` that are not negated."""
    return [m for m in pattern.finditer(sentence) if not is_negated(sentence, m.start())]


def has_affirmed(pattern: Pattern, sentence: str) -> bool:
    return any(not is_negated(sentence, m.start()) for m in pattern.finditer(sentence))
