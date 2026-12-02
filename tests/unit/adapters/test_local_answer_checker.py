"""The answer check's margin: best answer span inside the passage minus "no answer"."""

from __future__ import annotations

from postloom.adapters.llm.local_answer_checker import _margin  # pyright: ignore[reportPrivateUsage]

# <s> question </s></s> passage </s>: sequence ids None, 0, None, None, 1, 1, 1, None
SEQUENCE = [None, 0, None, None, 1, 1, 1, None]


def test_a_span_scoring_above_no_answer_gives_a_positive_margin() -> None:
    start = [1.0, 9.0, 0, 0, 4.0, 0.5, 0, 0]
    end = [1.0, 9.0, 0, 0, 0, 3.0, 0, 0]
    # The question's own tokens score highest, but only the passage can hold the answer.
    assert _margin(start, end, SEQUENCE) == (4.0 + 3.0) - (1.0 + 1.0)


def test_no_answer_scoring_highest_gives_a_negative_margin() -> None:
    start = [6.0, 0, 0, 0, 1.0, 0, 0, 0]
    end = [6.0, 0, 0, 0, 0, 1.0, 0, 0]
    assert _margin(start, end, SEQUENCE) == 2.0 - 12.0


def test_an_answer_cannot_end_before_it_starts() -> None:
    start = [0, 0, 0, 0, 0, 0, 5.0, 0]
    end = [0, 0, 0, 0, 5.0, 0, 0, 0]
    assert _margin(start, end, SEQUENCE) == 5.0 + 0.0
