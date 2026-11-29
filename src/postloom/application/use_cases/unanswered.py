"""The questions your library couldn't answer: a list of what it doesn't cover yet.

Every question about the whole library that ends in "not found" is kept (see
AskQuestion), counted when asked again, and removed once it gets an answer, for example
after you write about it. Questions about one article or person aren't kept: "not
found" there says nothing about the library.
"""

from __future__ import annotations

from postloom.application.errors import ApplicationError
from postloom.application.ports.unanswered import UnansweredLog, UnansweredQuestion


class UnansweredQuestions:
    def __init__(self, log: UnansweredLog | None) -> None:
        self._log = log

    @property
    def remembering(self) -> bool:
        return self._log is not None

    def list(self, limit: int | None = None) -> list[UnansweredQuestion]:
        if self._log is None:
            return []
        questions = self._log.questions()
        return questions if limit is None else questions[:limit]

    def forget(self, question: str) -> None:
        if not question.strip():
            raise ApplicationError("Say which question to forget.")
        if self._log is not None:
            self._log.forget(question)

    def clear(self) -> None:
        if self._log is not None:
            self._log.clear()
