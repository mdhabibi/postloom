"""The retrieval benchmark's library: every answer is placed exactly once."""

from collections import Counter
from pathlib import Path

import pytest
from scripts.eval import heldout
from scripts.eval.corpus import PEOPLE, THEMES
from scripts.eval.library import plan, questions

from postloom.application.use_cases.posts import SAME_TEXT
from postloom.domain.text import containment


def test_every_fact_is_in_exactly_one_item() -> None:
    items = plan()
    for theme in THEMES:
        mine = [it for it in items if it.theme is theme]
        for f, fact in enumerate(theme.facts):
            holders = [it for it in mine if f in it.facts]
            assert len(holders) == 1, fact.text
            assert fact.text in holders[0].body
            assert sum(fact.text in it.body for it in items) == 1
        for c, said in enumerate(theme.comment_facts):
            holders = [it for it in mine if c in it.comment_facts]
            assert len(holders) == 1, said.text
            assert [m.author_name for m in holders[0].comments if m.text == said.text] == [
                said.person
            ]


def test_the_year_has_thirty_articles_and_eighty_distinct_posts() -> None:
    items = plan()
    kinds = Counter(it.kind for it in items)
    assert kinds == {"article": 30, "post": 80}
    assert len({it.body for it in items if it.kind == "post"}) == 80
    assert all(it.comments for it in items)


def test_no_post_looks_like_an_edit_of_another() -> None:
    """postloom treats a post that mostly repeats an earlier one as an edit of it."""
    texts = [it.body if it.kind == "post" else it.announcement for it in plan()]
    worst = max(containment(a, b) for i, a in enumerate(texts) for b in texts[:i])
    assert worst < SAME_TEXT


def test_commenters_are_the_invented_people() -> None:
    names = {m.author_name for it in plan() for m in it.comments}
    assert names <= {*PEOPLE, "Alex Morgan"}


def test_items_have_references_writers_can_name() -> None:
    refs = [it.ref for it in plan()]
    assert len(set(refs)) == 110
    assert {r for r in refs if r.startswith("A")} == {f"A{n:02d}" for n in range(1, 31)}
    assert {r for r in refs if r.startswith("P")} == {f"P{n:02d}" for n in range(1, 81)}


def test_held_out_questions_are_valid_and_not_copied_from_the_benchmark() -> None:
    items = plan()
    held = [
        *heldout.load(items),
        *heldout.load(items, heldout.SECOND),
        *heldout.load(items, heldout.THIRD),
        *heldout.load(items, heldout.SEALED),
    ]
    originals = [q.text for q in questions(items)]
    for q in held:
        if q.kind == "when":
            continue  # "what did I write about <subject> in <month>" has one natural shape
        closest = max(originals, key=lambda o: heldout.overlap(q.text, o))
        assert heldout.overlap(q.text, closest) < 0.75, (q.text, closest)


def test_held_out_files_are_checked(tmp_path: Path) -> None:
    items = plan()
    bad = tmp_path / "bad.toml"
    bad.write_text('[[question]]\ntext = "Who said that?"\nanswers = ["P99"]\n', "utf-8")
    with pytest.raises(heldout.HeldOutError, match="unknown"):
        heldout.load(items, bad)
    bad.write_text('[[question]]\ntext = "Who?"\nanswers = []\nkind = "fact"\n', "utf-8")
    with pytest.raises(heldout.HeldOutError, match="kind"):
        heldout.load(items, bad)
    good = tmp_path / "good.toml"
    good.write_text(
        '[[question]]\ntext = "What did Lena say?"\nanswers = ["p01"]\n'
        '[[question]]\ntext = "Anything on GDPR?"\nanswers = []\n',
        "utf-8",
    )
    first, second = heldout.load(items, good)
    assert first.kind == "fact" and second.kind == "absent" and not second.gold
