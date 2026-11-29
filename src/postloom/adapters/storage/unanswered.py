"""The unanswered-question log, in the index database or in memory (tests)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

from postloom.adapters.storage.database import SqliteDatabase
from postloom.application.ports.unanswered import UnansweredQuestion, question_key, ranked

MAX_LENGTH = 500
"""Longer questions are kept shortened; the list is for reading, not replaying."""


class SqliteUnansweredLog:
    def __init__(self, database: SqliteDatabase) -> None:
        self._database = database

    def record(self, question: str, at: datetime) -> None:
        text = question.strip()[:MAX_LENGTH]
        key = question_key(text)
        if not key:
            return
        with self._database.transaction() as db:
            db.execute(
                "INSERT INTO unanswered (key, text, times, first_asked, last_asked) "
                "VALUES (?, ?, 1, ?, ?) ON CONFLICT(key) DO UPDATE SET text = excluded.text, "
                "times = times + 1, first_asked = MIN(first_asked, excluded.first_asked), "
                "last_asked = MAX(last_asked, excluded.last_asked)",
                (key, text, _utc(at), _utc(at)),
            )

    def forget(self, question: str) -> None:
        with self._database.transaction() as db:
            db.execute("DELETE FROM unanswered WHERE key = ?", (question_key(question),))

    def clear(self) -> None:
        with self._database.transaction() as db:
            db.execute("DELETE FROM unanswered")

    def questions(self) -> list[UnansweredQuestion]:
        rows = self._database.query(
            "SELECT key, text, times, first_asked, last_asked FROM unanswered"
        )
        return ranked(
            [
                UnansweredQuestion(
                    key=r["key"],
                    text=r["text"],
                    times=int(r["times"]),
                    first_asked=datetime.fromisoformat(r["first_asked"]),
                    last_asked=datetime.fromisoformat(r["last_asked"]),
                )
                for r in rows
            ]
        )


class InMemoryUnansweredLog:
    def __init__(self) -> None:
        self._questions: dict[str, UnansweredQuestion] = {}

    def record(self, question: str, at: datetime) -> None:
        text = question.strip()[:MAX_LENGTH]
        key = question_key(text)
        if not key:
            return
        seen = self._questions.get(key)
        self._questions[key] = (
            UnansweredQuestion(key, text, 1, at, at)
            if seen is None
            else replace(
                seen,
                text=text,
                times=seen.times + 1,
                first_asked=min(seen.first_asked, at),
                last_asked=max(seen.last_asked, at),
            )
        )

    def forget(self, question: str) -> None:
        self._questions.pop(question_key(question), None)

    def clear(self) -> None:
        self._questions.clear()

    def questions(self) -> list[UnansweredQuestion]:
        return ranked(list(self._questions.values()))


def _utc(at: datetime) -> str:
    """Stored in UTC, so the text compares in time order (MIN/MAX above)."""
    return (at if at.tzinfo is None else at.astimezone(UTC)).isoformat()
