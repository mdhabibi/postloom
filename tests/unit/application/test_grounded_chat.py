"""Chat answers from the library's graph and text, and says so when it has nothing."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from postloom.application.errors import ApplicationError
from postloom.application.ports.chat import ChatMessage, Role
from postloom.application.use_cases.ask_question import (
    NOT_FOUND,
    SYSTEM_PROMPT,
    asked_in_english,
    needs_translation,
)
from postloom.application.use_cases.plan_question import (
    PLAN_PROMPT,
    TRANSLATE_PROMPT,
    english_version,
    plan,
)
from postloom.domain.graph import NodeId
from postloom.domain.hops import Hop, Target, hop_in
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
    assert asked_in_english(question) is english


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
    # With no usable translation (here the model replies with nothing), the question is
    # searched as asked, and the reranker reads further down the list.
    library(tmp_path)
    reranker = ReadsFew(relevant=("caching41",))
    with open_home(tmp_path, chat=FakeChat(reply=""), reranker=reranker) as c:
        c.ask_question().sources("Which notes mention caching7 to caching41?")
        c.ask_question().sources("Welche Notizen nennen caching7 bis caching41?")
    english, german = reranker.batches
    assert english == 5 and german > 5  # all of the small pool, up to 30


# -- questions through the graph ---------------------------------------------------------------
def graph_lists(chat: FakeChat) -> str:
    """The lists worked out from the graph that the model was shown."""
    return chat.last_prompt.split("Worked out from the graph", 1)[-1] if chat.calls else ""


def test_who_commented_on_a_subject_is_worked_out_from_the_graph(tmp_path: Path) -> None:
    library(tmp_path)
    chat = FakeChat(reply="Jane and John [1].")
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        answer = c.ask_question().execute("Who commented on my articles about RAG?")
    (first,) = answer.sources  # the counted list alone: no threads to take other names from
    assert (first.kind, first.section) == ("graph", "Worked out from the graph")
    assert first.text.startswith(
        "The answer, worked out from the graph: 2 people commented on them, most comments "
        "first: Jane Example, John Sample."
    )
    assert (
        "- Jane Example (Senior ML Engineer at Acme Analytics; organisation: Acme Analytics): "
        "2 comments on 1"
    ) in first.text
    assert "- John Sample (Staff Engineer at Example Corp; organisation: Example Corp)" in (
        first.text
    )
    assert "Alex" not in first.text  # the author is not one of the commenters


def test_where_the_commenters_work_comes_from_their_headlines(tmp_path: Path) -> None:
    library(tmp_path)
    chat = FakeChat(reply="Acme Analytics and Example Corp [1].")
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        answer = c.ask_question().execute(
            "Which companies do the people who commented on RAG work at?"
        )
    card = answer.sources[0].text
    assert "work at 2 organisations, by their LinkedIn headlines: Acme Analytics, Example" in card
    assert "- Acme Analytics: Jane Example (2 comments)" in card
    assert "- Example Corp: John Sample (1 comments)" in card


def test_people_in_both_subjects_are_counted_not_guessed(tmp_path: Path) -> None:
    library(tmp_path)
    chat = FakeChat(reply="Jane and John [1].")
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        both = c.ask_question().execute("Who commented on both RAG and AI Agents?")
        neither = c.ask_question().execute("Who commented on both RAG and Shipping agents?")
    # "Caching basics" is filed under both topics; the series holds only "Agents in production".
    card = both.sources[0].text
    assert 'commented on both "RAG" and "AI Agents": Jane Example, John Sample.' in card
    assert '- Jane Example: 2 comments on "RAG", 2 on "AI Agents"' in card
    assert "Nobody commented on both." in neither.sources[0].text


def test_who_comments_most_overall_is_counted_across_the_library(tmp_path: Path) -> None:
    library(tmp_path)
    chat = FakeChat(reply="Jane [1].")
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        answer = c.ask_question().execute("Who comments the most?")
    assert "so the first is who commented most: Jane Example, John Sample." in (
        answer.sources[0].text
    )


def test_a_subject_with_nothing_on_it_is_searched_as_usual(tmp_path: Path) -> None:
    library(tmp_path)
    chat = FakeChat()
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        answer = c.ask_question().execute("Who commented on my posts about quantum chemistry?")
    assert (answer.text, answer.grounded) == (NOT_FOUND, False)


def test_what_a_person_comments_on_lists_their_articles_and_posts(tmp_path: Path) -> None:
    library(tmp_path)
    chat = FakeChat(reply="Caching [1].")
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        answer = c.ask_question().execute("Which of my subjects does Jane Example comment on?")
    card = next(s for s in answer.sources if s.kind == "graph")
    assert card.text.startswith("Everything Jane Example commented on: 2 comments on 1 of")
    assert '- "Caching basics" (undated): 2 comments' in card.text


def test_a_question_about_named_people_counts_only_them(tmp_path: Path) -> None:
    library(tmp_path)
    chat = FakeChat(reply="Yes [1].")
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        jane = c.ask_question().execute("Did Jane Example comment on my RAG articles?")
        corp = c.ask_question().execute("Has anyone from Acme Analytics commented on my RAG posts?")
    assert jane.sources[0].text.startswith(
        "The answer, worked out from the graph: of Jane Example, Jane Example commented"
    )
    assert "John Sample" not in jane.sources[0].text
    assert "of people at Acme Analytics (Jane Example), Jane Example commented" in (
        corp.sources[0].text
    )


# -- the model's two small steps: translating, and planning a question about people -------
@dataclass
class Translates(FakeChat):
    """Gives an English version of a question when asked to translate; answers otherwise."""

    english: str = ""

    def complete(self, system: str, messages: Sequence[ChatMessage]) -> str:
        self.calls.append((system, list(messages)))
        return self.english if system == TRANSLATE_PROMPT else self.reply


def test_a_question_in_another_language_is_searched_in_english(tmp_path: Path) -> None:
    library(tmp_path)
    chat = Translates(english="What do I say about caching41 caching42?", reply="Ja [1].")
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        answer = c.ask_question().execute("Was schreibe ich über caching41 und caching42?")
    assert answer.grounded and answer.sources[0].article_id == CACHING
    system, messages = chat.calls[-1]
    assert system == SYSTEM_PROMPT
    assert "Was schreibe ich über caching41" in messages[-1].text  # answered as asked


@pytest.mark.parametrize("question", ["random split on time ordered data", "p99 latency?"])
def test_english_and_bare_terms_are_not_translated(tmp_path: Path, question: str) -> None:
    library(tmp_path)
    chat = FakeChat()
    with open_home(tmp_path, chat=chat) as c:
        c.ask_question().sources(question)
    assert TRANSLATE_PROMPT not in [system for system, _ in chat.calls]


def test_a_reply_that_is_not_english_keeps_the_question_as_asked() -> None:
    echoed = english_version(FakeChat(reply="Was schreibe ich über Caching?"), "Was?")
    assert echoed is not None and needs_translation(echoed)  # so it is not used
    assert english_version(FakeChat(reply="کش چیست؟"), "کش چیست؟") is None
    assert english_version(FakeChat(reply='"Who commented on caching?"'), "Wer hat…?") == (
        "Who commented on caching?"
    )


def test_wording_the_patterns_miss_is_planned_by_the_model(tmp_path: Path) -> None:
    library(tmp_path)
    plan_reply = '{"asks_for": "people", "subjects": ["RAG"], "most": false}'
    chat = FakeChat(reply=plan_reply)
    question = "curious which folks keep showing up under my RAG writing"
    assert hop_in(question) is None
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        given = c.ask_question().sources(question)
    assert [s.kind for s in given] == ["graph"]
    assert "2 people commented on them" in given[0].text


@pytest.mark.parametrize(
    ("reply", "hop"),
    [
        (
            '{"asks_for": "organisations", "subjects": ["caching"], "most": false}',
            Hop(Target.ORGANISATIONS, ("caching",)),
        ),
        (
            'Sure! {"asks_for": "people", "subjects": ["agents", "caching"], "most": false}',
            Hop(Target.PEOPLE, ("agents", "caching")),
        ),
        ('{"asks_for": "people", "subjects": [], "most": true}', Hop(Target.PEOPLE, most=True)),
        ('{"asks_for": "subjects", "subjects": [], "most": false}', Hop(Target.SUBJECTS)),
        ('{"asks_for": "other", "subjects": [], "most": false}', None),
        ('{"asks_for": "people", "subjects": ["quantum chemistry"], "most": false}', None),
        ("not json", None),
    ],
)
def test_the_plan_is_read_strictly(reply: str, hop: Hop | None) -> None:
    question = "which folks weigh in on both my agents and caching posts, and where from"
    assert plan(FakeChat(reply=reply), question) == hop


def test_an_ordinary_question_is_not_sent_to_the_planner(tmp_path: Path) -> None:
    library(tmp_path)
    chat = FakeChat()
    with open_home(tmp_path, chat=chat) as c:
        c.ask_question().sources("Which conference did I speak at in Berlin?")
    assert PLAN_PROMPT not in [system for system, _ in chat.calls]


def test_a_partly_read_question_is_planned_by_the_model(tmp_path: Path) -> None:
    library(tmp_path)
    question = "which readers discuss both my RAG stuff and my AI Agents stuff"
    assert hop_in(question) is not None and not hop_in(question).subjects  # type: ignore[union-attr]
    chat = FakeChat(reply='{"asks_for": "people", "subjects": ["RAG", "AI Agents"], "most": false}')
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        given = c.ask_question().sources(question)
    assert 'commented on both "RAG" and "AI Agents"' in given[0].text


def test_an_organisation_is_never_a_subject(tmp_path: Path) -> None:
    library(tmp_path)
    chat = FakeChat(reply='{"asks_for": "people", "subjects": ["Acme Analytics"], "most": false}')
    with open_home(tmp_path, chat=chat, min_similarity=STRICT) as c:
        given = c.ask_question().sources("What have commenters from Acme Analytics shared?")
    assert "graph" not in [s.kind for s in given]
