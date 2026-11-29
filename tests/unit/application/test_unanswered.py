"""Questions about the library that found nothing are kept, counted and dropped once
they get an answer, so the user sees what their library doesn't cover yet."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from postloom.adapters.storage.database import SqliteDatabase
from postloom.adapters.storage.unanswered import InMemoryUnansweredLog, SqliteUnansweredLog
from postloom.application.ports.unanswered import UnansweredLog, question_key
from postloom.bootstrap import build_container
from postloom.settings import Settings
from tests.fakes import FakeChat, FakeEmbedder, FakeReranker, FixedClock
from tests.home_support import CACHING, library, open_home

NOTHING = FakeReranker(relevant=("nothing like this",))
"""Finds no answer to anything."""
CACHE_ANSWERS = FakeReranker(relevant=("caching41",))
MONDAY = datetime(2026, 11, 30, 9, 0, tzinfo=UTC)
TUESDAY = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def test_a_library_question_that_finds_nothing_is_kept(tmp_path: Path) -> None:
    library(tmp_path)
    with open_home(tmp_path, chat=FakeChat(), reranker=NOTHING) as c:
        answer = c.ask_question().execute("How did we handle GDPR deletion requests?")
        kept = c.unanswered().list()
    assert answer.remembered and not answer.grounded
    assert [(q.text, q.times) for q in kept] == [("How did we handle GDPR deletion requests?", 1)]


def test_asking_again_in_other_capitals_counts_it_again(tmp_path: Path) -> None:
    library(tmp_path)
    clock = FixedClock()
    with open_home(tmp_path, clock, chat=FakeChat(), reranker=NOTHING) as c:
        c.ask_question().execute("What about RLHF?")
        clock.advance(days=1)
        c.ask_question().execute("what about  rlhf")
        (kept,) = c.unanswered().list()
    assert (kept.text, kept.times) == ("what about  rlhf", 2)
    assert kept.last_asked > kept.first_asked


def test_a_question_leaves_the_list_once_it_has_an_answer(tmp_path: Path) -> None:
    library(tmp_path)
    with open_home(tmp_path, chat=FakeChat(), reranker=NOTHING) as c:
        c.ask_question().execute("caching41 threshold?")
    with open_home(tmp_path, chat=FakeChat(reply="Like this [1]."), reranker=CACHE_ANSWERS) as c:
        answer = c.ask_question().execute("Caching41 threshold")
        kept = c.unanswered().list()
    assert answer.grounded and answer.sources[0].article_id == CACHING
    assert not answer.remembered and kept == []


def test_questions_about_one_article_are_not_kept(tmp_path: Path) -> None:
    library(tmp_path)
    with open_home(tmp_path, chat=FakeChat(reply="It doesn't say."), reranker=NOTHING) as c:
        c.ask_question().execute("What about GDPR?", article_id=CACHING)
        assert c.unanswered().list() == []


def test_keeping_questions_can_be_turned_off(tmp_path: Path) -> None:
    library(tmp_path)
    settings = Settings(home=tmp_path, remember_unanswered=False)
    with build_container(
        settings, embedder=FakeEmbedder(), chat=FakeChat(), reranker=NOTHING, clock=FixedClock()
    ) as c:
        answer = c.ask_question().execute("What about GDPR?")
        found = c.unanswered()
        assert not answer.remembered
        assert not found.remembering and found.list() == []


def test_the_list_survives_a_restart_and_can_be_forgotten(tmp_path: Path) -> None:
    library(tmp_path)
    with open_home(tmp_path, chat=FakeChat(), reranker=NOTHING) as c:
        c.ask_question().execute("What about GDPR?")
        c.ask_question().execute("What about Rust?")
    with open_home(tmp_path, chat=FakeChat()) as c:
        found = c.unanswered()
        assert {q.text for q in found.list()} == {"What about GDPR?", "What about Rust?"}
        found.forget("what about gdpr")
        assert [q.text for q in found.list()] == ["What about Rust?"]
        found.clear()
        assert found.list() == []


def test_both_logs_rank_the_most_asked_first_then_the_latest() -> None:
    database = SqliteDatabase()
    logs: list[UnansweredLog] = [SqliteUnansweredLog(database), InMemoryUnansweredLog()]
    for log in logs:
        log.record("once, older", MONDAY)
        log.record("twice", MONDAY)
        log.record("Twice?", MONDAY)
        log.record("once, newer", TUESDAY)
        log.record("   ", TUESDAY)
        assert [q.key for q in log.questions()] == ["twice", "once, newer", "once, older"]
    database.close()


def test_a_question_key_ignores_case_spacing_and_end_punctuation() -> None:
    assert question_key("  What about\nRLHF ?! ") == question_key("what about rlhf")
