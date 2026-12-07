"""Questions answered by following the graph rather than by one passage.

"Who commented on my fine-tuning posts?" names no person and is answered by no sentence:
it starts from a subject, goes to the articles and posts about it, then to the people who
commented on them. This module reads such a question, deterministically and in English:
what it asks for (people, organisations or subjects), what it starts from (one or two
subjects, or a person named elsewhere) and whether it wants a ranking ("most").

Anything this doesn't recognise is not a graph question, and is searched as before.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from postloom.domain.periods import without_dates


class Target(StrEnum):
    PEOPLE = "people"
    ORGANISATIONS = "organisations"
    SUBJECTS = "subjects"


@dataclass(frozen=True, slots=True)
class Hop:
    target: Target
    subjects: tuple[str, ...] = ()
    """What the question starts from; two when it asks for people in both."""
    most: bool = False
    """Ranked: who comments most, the subject they discuss most."""

    @property
    def both(self) -> bool:
        return len(self.subjects) > 1


_ORGANISATIONS = re.compile(
    r"\b(which|what) (\w+ )?(companies|company|organi[sz]ations?|employers?|firms?|"
    r"teams)\b|\bwhere do (the )?(people|commenters|readers|they)\b.*\bwork\b|"
    r"\b(companies|organi[sz]ations) (are|do) (the )?(people|commenters|readers)\b",
    re.IGNORECASE,
)
_SUBJECTS = re.compile(
    r"\b(which|what) (of my )?(subjects|topics|themes|areas)\b|"
    r"\bon which (subjects|topics)\b|\bwhat does \w+( \w+)? (usually |most )?"
    r"(comment|write|talk|engage|respond|react)( (on|about|with|to))?\b",
    re.IGNORECASE,
)
_PEOPLE = re.compile(
    r"^\s*(who|whom|whose)\b|\b(which|what) (other |single )?(people|persons?|commenters?|"
    r"readers?|followers|colleagues|ones)\b|\bwho (else )?(has|have|had|did|does|do|is|are|"
    r"comments?|commented|left|wrote|replied|joined|asked|discussed|shows?|appears?)\b|"
    r"\b(has|have|did|does|do|is there) (anyone|anybody|someone|somebody|any of)\b|"
    r"\b(everyone|everybody|anyone|anybody) who\b|\bdid [A-Z]\w+ (\w+ )?(ever )?comment\b",
    re.IGNORECASE,
)
_ABOUT_PEOPLE = re.compile(
    r"\b(comment(s|ed|ing)?|discuss(es|ed|ing)?|discussion|replied|replies|react(s|ed)?|"
    r"engag(e|es|ed)|joined|wrote under|left (a )?comments?|commenters?|readers?|"
    r"shows? up|turns? up|appears?)\b",
    re.IGNORECASE,
)
"""A people or organisation question is about the conversation under the writing: "who wrote
about X" asks for an author, which a library of one author's writing answers differently."""
_MOST = re.compile(r"\b(most|the most|more than anyone|most often|most active)\b", re.IGNORECASE)
_START = re.compile(r"\b(about|on|regarding|concerning|around)\s+", re.IGNORECASE)
_WRAPPING = re.compile(
    r"^(?:(?:both|either|all|any|of|the|my|our|your|what i wrote|what i posted|"
    r"posts?|articles?|writing|pieces?|content|threads?|discussions?|comments?|"
    r"(?:about|on|regarding|under))\s+)+",
    re.IGNORECASE,
)
_TRAILING = re.compile(
    r"(?:\s+(?:posts?|articles?|writing|pieces?|content|threads?|work|at|most|more|"
    r"often|again|lately|recently|so far|too|please))+$",
    re.IGNORECASE,
)
_TAIL = re.compile(
    r"\s+(?:work(?:s|ed)?\b|do they\b|are they\b|most\b|the most\b|more than\b|"
    r"come from\b).*$",
    re.IGNORECASE,
)
_PAIR = re.compile(r"^(?:both\s+)?(.+?)\s+(?:and|as well as|&)\s+(?:also\s+)?(?:on\s+)?(.+)$")


def hop_in(question: str) -> Hop | None:
    """The graph question in ``question``, if it is one."""
    text = " ".join(question.strip().rstrip("?.! ").split())
    if _SUBJECTS.search(text):
        return Hop(Target.SUBJECTS, most=bool(_MOST.search(text)))
    if _ORGANISATIONS.search(text):
        target = Target.ORGANISATIONS
    elif _PEOPLE.search(text) and _ABOUT_PEOPLE.search(text):
        target = Target.PEOPLE
    else:
        return None
    subjects = _subjects(text)
    return Hop(target, subjects, most=bool(_MOST.search(text)))


_MY_SUBJECT = re.compile(
    r"\bmy\s+((?:(?!my\b)[\w-]+\s+){0,7}?[\w-]+?)\s+(?:posts?|articles?|pieces?|writing|"
    r"content|threads?)\b",
    re.IGNORECASE,
)
"""A subject named before what it is about: "my vision and OCR posts", "my caching writing"."""
_NOT_A_SUBJECT = re.compile(r"^(?:own|latest|recent|last|new|older|other|best|first)$", re.I)
_SECOND = re.compile(
    r"\s+(?:and|as well as|&)\s+(?:also\s+)?(?:on\s+|about\s+|under\s+)?(?:my|what i wrote "
    r"(?:about|on))\s+",
    re.IGNORECASE,
)
"""Where a second subject starts: "caching and on my agent posts", "X as well as my Y"."""


def _subjects(text: str) -> tuple[str, ...]:
    """The subject(s) a question starts from: "my caching posts" -> ("caching",); after the
    first "on" or "about" otherwise ("who commented on my posts about fine-tuning"). Two
    when it asks for both ("both caching and agents", "my X posts and my Y posts")."""
    text = without_dates(text).replace("(", " ").replace(")", " ")
    named = [_clean(m[1]) for m in _MY_SUBJECT.finditer(text)]
    named = [n for n in named if n and not _NOT_A_SUBJECT.match(n)]
    if named:
        return tuple(dict.fromkeys(named))[:2]
    start = _START.search(text)
    if start is None:
        return ()
    rest = _TAIL.sub("", text[start.end() :]).split(",")[0]
    parts = _SECOND.split(rest, maxsplit=1)
    if len(parts) == 2:
        return tuple(p for p in (_clean(parts[0]), _clean(parts[1])) if p)
    both = re.search(r"\bboth\b", rest, re.IGNORECASE) is not None
    rest = _clean(rest)
    if not rest:
        return ()
    pair = _PAIR.match(rest) if both else None
    if pair:
        return tuple(s for s in (_clean(pair[1]), _clean(pair[2])) if s)
    return (rest,)


def _clean(phrase: str) -> str:
    previous = None
    while previous != phrase:
        previous = phrase
        phrase = _TRAILING.sub("", _WRAPPING.sub("", phrase.strip(" ,;:"))).strip(" ,;:")
    return phrase
