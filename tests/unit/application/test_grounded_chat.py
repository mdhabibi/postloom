"""Chat answers from the library's graph and text, and says so when it has nothing."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from postloom.application.errors import ApplicationError
from postloom.application.ports.chat import ChatMessage, Role
from postloom.application.use_cases.ask_question import DETAIL_CHECK, NOT_FOUND, _english
from postloom.domain.graph import NodeId
from tests.fakes import FakeChat, FakeReranker
from tests.home_support import AGENTS, CACHING, JANE, library, open_home

STRICT = 0.99
"""A similarity cutoff nothing reaches, to show what keywords and the graph find alone."""


def kinds(chat: FakeChat) -> list[str]:
    """The heading line of every source the model was shown."""
    prompt = chat.last_prompt
    return [line for line in prompt.splitlines() if line.startswith("[")]


# -- named things come from the graph -----------------------------------------------------
def test_a_question_naming_a_person_gets_their_facts_and_conversations(tmp_path: Path) -> None:
    library(tmp_path)
    chat = FakeChat(reply="She asked how to choose the threshold [2] and is a caching contact [1].")
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        answer = c.ask_question().execute("What did Jane ask me?")
    assert answer.grounded and not answer.uncited
    card, conversation = answer.sources
    assert (card.kind, card.person_id, card.article_id) == ("person", JANE, None)
    assert "Your private notes about them: Met at PyCon." in card.text
    assert "Senior ML Engineer at Acme Analytics" in card.text
    assert "Activity: 2 messages on 1 articles" in card.text
    assert (conversation.kind, conversation.article_id) == ("comments", CACHING)
    assert "Jane Example: How do you choose the distance threshold" in conversation.text
    assert "You (replying to Jane Example): @Jane Example I start from" in conversation.text
    assert "John Sample" not in chat.last_prompt.split("Your library | Overview")[0]


def test_topics_and_series_named_in_a_question_are_listed_from_the_graph(tmp_path: Path) -> None:
    library(tmp_path)
    chat = FakeChat(reply="One article [1]; the series has one part [2].")
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        answer = c.ask_question().execute("Which articles about AI Agents are in Shipping agents?")
    topic, series = answer.sources
    assert (topic.kind, series.kind) == ("topic", "series")
    assert "Articles and posts in this topic (3):" in topic.text
    assert '- "Agents in production" (undated; series: Shipping agents)' in topic.text
    assert series.text.startswith("Series: Shipping agents (1 articles)")


def test_questions_about_the_library_are_answered_from_an_overview(tmp_path: Path) -> None:
    library(tmp_path)
    chat = FakeChat(reply="Three [1].")
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        answer = c.ask_question().execute("How many articles have I written?")
    (overview,) = answer.sources
    assert overview.kind == "library"
    assert overview.text.startswith("The library has 3 articles, 0 posts")
    assert "5 comments and 2 people" in overview.text
    assert "1 comments have no reply" in overview.text  # John's
    assert '- "Caching basics" (undated); topics: RAG, AI Agents; comments: 5' in overview.text
    assert "- Jane Example, Senior ML Engineer at Acme Analytics: 2 messages" in overview.text


# -- and nothing is made up ----------------------------------------------------------------
def test_an_unrelated_question_is_not_sent_to_the_model(tmp_path: Path) -> None:
    library(tmp_path)
    chat = FakeChat()
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        answer = c.ask_question().execute("What is the capital of France?")
    assert (answer.text, answer.grounded, answer.sources) == (NOT_FOUND, False, ())
    assert chat.calls == []


@pytest.mark.parametrize(
    "question",
    [
        "Who scored in the last World Cup final?",
        "Which conference did I speak at in Berlin?",
        "What did I post about my holiday in Japan?",
    ],
)
def test_who_which_or_post_alone_dont_make_a_question_about_the_library(
    tmp_path: Path, question: str
) -> None:
    # The overview answers counting, listing and ranking. Given alone for any other
    # question, a model answers from it anyway; that question is "not found".
    library(tmp_path)
    chat = FakeChat()
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        answer = c.ask_question().execute(question)
    assert (answer.text, answer.grounded) == (NOT_FOUND, False)
    assert chat.calls == []


@pytest.mark.parametrize(
    "question",
    [
        "Which article got the most comments?",
        "Who comments the most?",
        "What's my latest post?",
        "Which comments have I not replied to yet?",
        "What topics do I write about?",
    ],
)
def test_questions_about_the_whole_library_still_get_the_overview(
    tmp_path: Path, question: str
) -> None:
    library(tmp_path)
    with open_home(tmp_path, chat=FakeChat(), min_similarity=STRICT) as c:
        given = c.ask_question().sources(question)
    assert "library" in [s.kind for s in given]


def test_common_words_alone_are_not_evidence(tmp_path: Path) -> None:
    library(tmp_path)
    chat = FakeChat()
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        # "an", "to" and "introduction" all occur in the library; the subject does not.
        answer = c.ask_question().execute("Give me an introduction to quantum chemistry")
    assert not answer.grounded and chat.calls == []


def test_citations_that_match_no_source_are_removed_and_flagged(tmp_path: Path) -> None:
    library(tmp_path)
    chat = FakeChat(reply="It is definitely covered [7], trust me [12].")
    with open_home(tmp_path, chat=chat) as c:
        answer = c.ask_question().execute("caching0 caching1 caching2")
    assert answer.text == "It is definitely covered, trust me."
    assert answer.sources == () and answer.uncited


# -- passages: comments, exact words, follow-ups ------------------------------------------
def test_what_people_wrote_in_comments_can_be_found(tmp_path: Path) -> None:
    library(tmp_path)
    chat = FakeChat(reply="John asked for it [1].")
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        answer = c.ask_question().execute("Did anyone ask about cache invalidation?")
        found = c.search().execute("love a part on invalidation")
    (source, *_) = answer.sources
    assert (source.kind, source.article_id) == ("comments", CACHING)
    assert source.section == "Comments: thread started by John Sample"
    assert source.text.startswith("John Sample: Great series.")
    best = found.results[0]
    assert best.article_id == CACHING and best.passages[0].kind == "comments"


def test_posts_are_searched_too(tmp_path: Path) -> None:
    library(tmp_path)
    with open_home(tmp_path) as c:
        found = c.search().execute("New article Agents in production")
    assert found.results[0].article_id == AGENTS
    assert "post" in {p.kind for p in found.results[0].passages}


def test_exact_words_are_found_even_below_the_similarity_cutoff(tmp_path: Path) -> None:
    library(tmp_path)
    chat = FakeChat()
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        answer = c.ask_question().execute("caching41 caching42")
    assert answer.grounded and answer.sources[0].article_id == CACHING


def test_a_follow_up_is_searched_together_with_the_question_before_it(tmp_path: Path) -> None:
    library(tmp_path)
    chat = FakeChat()
    history = [
        ChatMessage(Role.USER, "What do I say about caching41 caching42?"),
        ChatMessage(Role.ASSISTANT, "You list them [1]."),
    ]
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        alone = c.ask_question().execute("Can you expand on that?")
        assert not alone.grounded  # nothing to go on without the conversation
        answer = c.ask_question().execute("Can you expand on that?", history=history)
    assert answer.grounded and answer.sources[0].article_id == CACHING
    assert [m.role for m in chat.calls[-1][1]] == [Role.USER, Role.ASSISTANT, Role.USER]


# -- one person ------------------------------------------------------------------------------
def test_questions_on_a_persons_page_see_only_that_person(tmp_path: Path) -> None:
    library(tmp_path)
    chat = FakeChat(reply="Thresholds [2].")
    with open_home(tmp_path, chat=chat) as c:
        answer = c.ask_question().execute("What does she care about?", person_id=JANE)
        shown = kinds(chat)
        assert shown == [
            "[1] Jane Example | What you know about them",
            "[2] Caching basics | Conversation with Jane Example",
        ]
        assert answer.sources[0].section == "Conversation with Jane Example"
        with pytest.raises(ApplicationError, match="Unknown person"):
            c.ask_question().execute("Who?", person_id=NodeId("person:nobody"))


def test_a_deleted_persons_words_can_no_longer_be_found(tmp_path: Path) -> None:
    library(tmp_path)
    chat = FakeChat()
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        assert c.search().execute("distance threshold").results
        c.delete_person().execute(JANE)
        assert c.search().execute("distance threshold").results == ()
        answer = c.ask_question().execute("What did Jane ask about the distance threshold?")
    assert "Jane" not in chat.last_prompt.split("Question:")[0] if chat.calls else True
    assert not any(s.kind == "person" for s in answer.sources)


# -- one detail: checked before it is answered ------------------------------------------------
class ScriptedChat(FakeChat):
    """Replies in turn: first to the check, then with the answer."""

    def __init__(self, *replies: str) -> None:
        super().__init__()
        self.replies = list(replies)

    def complete(self, system: str, messages: Sequence[ChatMessage]) -> str:
        self.calls.append((system, list(messages)))
        return self.replies.pop(0)


def test_a_detail_no_source_states_is_not_answered(tmp_path: Path) -> None:
    library(tmp_path)
    chat = ScriptedChat("NONE")
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        answer = c.ask_question().execute("Which store, caching41 caching42?")
    assert not answer.grounded and answer.sources == ()
    assert answer.text.startswith("Your library touches on this, but none of it says the answer.")
    assert "\u201cCaching basics\u201d" in answer.text
    (only,) = chat.calls  # the check; the answer was never asked for
    assert only[1][-1].text.endswith(DETAIL_CHECK)


def test_a_detail_a_source_states_is_answered_from_the_same_sources(tmp_path: Path) -> None:
    library(tmp_path)
    chat = ScriptedChat("[1]", "Redis [1].")
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        answer = c.ask_question().execute("Which store, caching41 caching42?")
    assert answer.grounded and answer.text == "Redis [1]."
    check, asked = (call[1][-1].text for call in chat.calls)
    assert check == asked + DETAIL_CHECK  # same sources, so the model's cache serves both


@pytest.mark.parametrize("reply", ["", "I am not sure.", "[1] states it", "NONE of them [2]"])
def test_a_check_reply_that_isnt_a_clear_none_lets_the_question_through(
    tmp_path: Path, reply: str
) -> None:
    library(tmp_path)
    chat = ScriptedChat(reply, "Redis [1].")
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        answer = c.ask_question().execute("Which store, caching41 caching42?")
    assert answer.grounded and len(chat.calls) == 2


@pytest.mark.parametrize(
    "question",
    [
        "What have people said about caching41 caching42?",  # everything on a subject
        "What did Jane ask me?",  # a named person
        "How many articles have I written?",  # the library
    ],
)
def test_questions_answered_from_many_sources_are_not_checked(
    tmp_path: Path, question: str
) -> None:
    library(tmp_path)
    chat = FakeChat(reply="NONE")
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        answer = c.ask_question().execute(question)
    assert answer.grounded and answer.text == "NONE"  # the reply was taken as the answer
    (only,) = chat.calls
    assert not only[1][-1].text.endswith(DETAIL_CHECK)


# -- questions in other languages -------------------------------------------------------------
@pytest.mark.parametrize(
    ("question", "english"),
    [
        ("Which company caches retrieval results?", True),
        ("how long do we keep a cached answer around", True),
        ("Was hat Lena über Caching gesagt?", False),
        ("Welche Firma speichert Antworten im Cache?", False),
        ("چه کسی درباره کش نوشت؟", False),
        ("p99 latency?", False),
    ],
)
def test_questions_in_other_languages_are_recognised(question: str, english: bool) -> None:
    assert _english(question) is english


@dataclass
class ReadsFew(FakeReranker):
    """Reads only the best 5, and records how many passages it was given."""

    batches: list[int] = field(default_factory=list[int])

    @property
    def reads(self) -> int:
        return 5

    def scores(self, query: str, passages: Sequence[str]) -> list[float]:
        self.batches.append(len(passages))
        return super().scores(query, passages)


def test_the_reranker_reads_further_for_a_question_in_another_language(tmp_path: Path) -> None:
    library(tmp_path)
    reranker = ReadsFew(relevant=("caching41",))
    with open_home(tmp_path, chat=FakeChat(), reranker=reranker) as c:
        c.ask_question().sources("Which notes mention caching7 to caching41?")
        c.ask_question().sources("Welche Notizen nennen caching7 bis caching41?")
    english, german = reranker.batches
    assert english == 5 and german > 5  # all of the small pool, up to 30
