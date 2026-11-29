"""Questions about the library that postloom couldn't answer, kept so the user can see them.

They are the user's own words, kept only on this computer, in the index database next
to the usage ledger. Asking the same question again (in any capitalisation, with or
without the question mark) counts it again instead of adding a row. A later answer
removes it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True, slots=True)
class UnansweredQuestion:
    key: str
    """The question, normalised; identifies it."""
    text: str
    """How it was last asked."""
    times: int
    first_asked: datetime
    last_asked: datetime


class UnansweredLog(Protocol):
    def record(self, question: str, at: datetime) -> None: ...

    def forget(self, question: str) -> None:
        """Remove it, given its key or any wording with the same key."""
        ...

    def clear(self) -> None: ...

    def questions(self) -> list[UnansweredQuestion]:
        """Most asked first, then most recent."""
        ...


def question_key(question: str) -> str:
    """'What about  RLHF?' and 'what about rlhf' are the same question."""
    return re.sub(r"\s+", " ", question.casefold()).strip().rstrip("?!.").strip()


def ranked(questions: list[UnansweredQuestion]) -> list[UnansweredQuestion]:
    by_recent = sorted(questions, key=lambda q: q.last_asked, reverse=True)
    return sorted(by_recent, key=lambda q: q.times, reverse=True)
