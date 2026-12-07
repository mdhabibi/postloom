"""Reading a question that is answered by following the graph."""

from __future__ import annotations

import pytest

from postloom.domain.hops import Hop, Target, hop_in

PEOPLE, ORGANISATIONS, SUBJECTS = Target.PEOPLE, Target.ORGANISATIONS, Target.SUBJECTS


@pytest.mark.parametrize(
    ("question", "hop"),
    [
        ("Who commented on my posts about fine-tuning?", Hop(PEOPLE, ("fine-tuning",))),
        (
            "Which people have joined the discussion on AI agents in production?",
            Hop(PEOPLE, ("AI agents in production",)),
        ),
        (
            "Who has left comments under what I wrote on monitoring LLM apps?",
            Hop(PEOPLE, ("monitoring LLM apps",)),
        ),
        (
            "Which companies do the people commenting on semantic caching work at?",
            Hop(ORGANISATIONS, ("semantic caching",)),
        ),
        ("Where do the people who comment on my RAG posts work?", Hop(ORGANISATIONS, ("RAG",))),
        ("Which of my subjects does Lena Okafor comment on?", Hop(SUBJECTS)),
        ("What topics does Hana Lindqvist usually discuss under my posts?", Hop(SUBJECTS)),
        (
            "Who commented on both semantic caching and fine-tuning?",
            Hop(PEOPLE, ("semantic caching", "fine-tuning")),
        ),
        (
            "Who comments most on my GPU serving and inference cost posts?",
            Hop(PEOPLE, ("GPU serving and inference cost",), most=True),
        ),
        ("Who comments the most?", Hop(PEOPLE, most=True)),
    ],
)
def test_questions_through_the_graph_are_read(question: str, hop: Hop) -> None:
    assert hop_in(question) == hop


@pytest.mark.parametrize(
    "question",
    [
        "What did Jane ask me?",
        "Who scored in the last World Cup final?",
        "Which articles about AI Agents are in Shipping agents?",
        "What have people said in the comments about semantic caching?",
        "What did people from Quillbase say about caching?",
        "Who wrote the paper on LoRA that I cited?",
    ],
)
def test_other_questions_are_not(question: str) -> None:
    assert hop_in(question) is None


@pytest.mark.parametrize(
    ("question", "hop"),
    [
        (
            "Has anyone from Acme commented on my vision and OCR posts?",
            Hop(PEOPLE, ("vision and OCR",)),
        ),
        ("When I write about evals, who shows up in the comments?", Hop(PEOPLE, ("evals",))),
        (
            "Who comments on both my caching posts and my agent posts?",
            Hop(PEOPLE, ("caching", "agent")),
        ),
        ("Who commented on my caching articles in March 2026?", Hop(PEOPLE, ("caching",))),
        (
            "My security writing: which firms are the commenters from?",
            Hop(ORGANISATIONS, ("security",)),
        ),
        ("What does Jane engage with in my writing?", Hop(SUBJECTS)),
    ],
)
def test_other_wordings_are_read_too(question: str, hop: Hop) -> None:
    assert hop_in(question) == hop
