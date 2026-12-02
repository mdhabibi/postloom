"""The benchmark at ten times the size: does finding answers hold when the library grows?

    PYTHONPATH=. uv run python scripts/eval/scale.py --embedder local --out .eval

The one-year library (110 articles and posts) is built and measured, then about 1,000
more articles and posts are added: ten earlier years of writing on the same subjects,
in the same vocabulary, with their comments, but without the benchmark's facts. Every
question keeps its right answer, now among ten times as many passages that look like it.
The same questions are measured again, with the time each takes.

Broad questions ("what have people said about...") are left out: at ten times the
size, every earlier post on the subject belongs in their answer too, so their score
is not comparable between the two sizes.
"""

from __future__ import annotations

import argparse
import json
import random
import resource
import statistics
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta
from functools import partial
from pathlib import Path

import postloom.application.use_cases.ask_question as ask_module
from postloom.adapters.llm.local_reranker import LocalReranker
from postloom.application.ports.embeddings import EmbeddingProvider
from postloom.application.ports.reranker import Reranker
from postloom.application.ports.thread_parser import ParsedMessage
from postloom.bootstrap import build_container
from postloom.domain.text import shingles
from postloom.settings import Settings
from scripts.eval.corpus import GENERIC_COMMENTS, OWNER, OWNER_LINE, PEOPLE, THEMES, Theme
from scripts.eval.library import LEADS, Item, Question, add_items, build_library, questions, story
from scripts.eval.run import embedder_for
from tests.fakes import FakeChat

FIRST_DAY = date(2015, 12, 1)
LAST_DAY = date(2025, 11, 1)
"""Before the benchmark's year, so no question about a month gains new answers."""
ARTICLES_PER_THEME = 30
POSTS_PER_THEME = 80
SAME_TEXT = 0.5
TRIES = 50


def fillers(existing: list[Item], seed: int = 11) -> list[Item]:
    """Ten earlier years on the same subjects, without the facts the questions ask about,
    each distinct from everything already pasted, ``existing`` included."""
    rng = random.Random(seed)
    span = (LAST_DAY - FIRST_DAY).days
    items: list[Item] = []
    pasted = [shingles(it.text) for it in existing]
    for theme in THEMES:
        for n in range(ARTICLES_PER_THEME):
            day = FIRST_DAY + timedelta(days=rng.randrange(span))
            sections: list[str] = []
            for heading in rng.sample(list(theme.headings), min(3, len(theme.headings))):
                lines = [*rng.sample(theme.filler, 2), story(rng)]
                rng.shuffle(lines)
                sections.append(f"## {heading}\n\n" + " ".join(lines))
            title = f"{theme.phrase.capitalize()}, field notes {n + 1} ({day.year})"
            heads = [section.splitlines()[0].removeprefix("## ") for section in sections]
            announcement = _distinct(partial(_announcement, rng, title, heads, day), pasted)
            items.append(Item(theme, "article", day, title, "\n\n".join(sections), announcement))
        for n in range(POSTS_PER_THEME):
            day = FIRST_DAY + timedelta(days=rng.randrange(span))
            body = _distinct(partial(_post, rng, theme, n, day), pasted)
            items.append(Item(theme, "post", day, body.splitlines()[0], body))
    for item in items:
        _comments(item, rng)
    return items


def _distinct(make: Callable[[], str], pasted: list[frozenset[str]]) -> str:
    """A new text that shares less than half its wording with every one pasted before:
    postloom takes two pastes that share more for the same item."""
    for _ in range(TRIES):
        text = make()
        mine = shingles(text)
        if all(len(mine & other) < SAME_TEXT * min(len(mine), len(other)) for other in pasted):
            pasted.append(mine)
            return text
    raise SystemExit("Couldn't generate a distinct item; raise TRIES or vary the templates.")


def _announcement(rng: random.Random, title: str, heads: list[str], day: date) -> str:
    return (
        f"New article: {title}. It covers {', '.join(heads[:-1])} and {heads[-1]}, "
        f"as I saw them in {day:%B %Y}.\n\n{story(rng)} {story(rng)}"
    )


def _post(rng: random.Random, theme: Theme, n: int, day: date) -> str:
    opening = f"{rng.choice(LEADS)} Back to {theme.phrase}, note {n + 1}."
    lines = [story(rng), story(rng), story(rng), rng.choice(theme.filler)]
    if rng.random() < 0.3:
        lines.insert(1, rng.choice(theme.near_misses))
    return f"{opening}\n\n" + " ".join(lines) + f"\n\n({day:%B %Y})"


def _comments(item: Item, rng: random.Random) -> None:
    crowd = [name for name, (_, themes) in PEOPLE.items() if item.theme.key in themes]
    messages: list[ParsedMessage] = []
    for _ in range(rng.randint(1, 4)):
        who = rng.choice(crowd)
        what = rng.choice(item.theme.comments if rng.random() < 0.7 else GENERIC_COMMENTS)
        messages.append(
            ParsedMessage(
                author_name=who, author_headline=PEOPLE[who][0], text=what, posted_label="3w"
            )
        )
        if rng.random() < 0.2:
            messages.append(
                ParsedMessage(
                    author_name=OWNER,
                    author_headline=OWNER_LINE,
                    is_post_author=True,
                    text=f"Thanks, {who.split()[0]}!",
                    posted_label="3w",
                    thread=len(messages) - 1,
                    reply_to=len(messages) - 1,
                )
            )
    item.comments = messages


def measure(
    home: Path, embedder: EmbeddingProvider, asked: list[Question], reranker: Reranker | None
) -> dict[str, object]:
    settings = replace(Settings.load(home), reranking=reranker is not None)
    answerable = [q for q in asked if q.gold]
    absent = [q for q in asked if not q.gold]
    found = empty = 0
    times: list[float] = []
    with build_container(settings, embedder=embedder, chat=FakeChat(), reranker=reranker) as c:
        ask = c.ask_question()
        ask.sources(asked[0].text)  # load the models before timing
        for q in asked:
            start = time.perf_counter()
            given = {s.article_id for s in ask.sources(q.text) if s.article_id is not None}
            times.append(time.perf_counter() - start)
            if q.gold:
                found += bool(given & q.gold)
            else:
                empty += not given
        articles = len(list(c.repository.list_articles()))
        items = len(list(c.repository.list_posts()))  # an article's announcement is its post
    times.sort()
    return {
        "items": items,
        "articles": articles,
        "answerable_found": round(100 * found / len(answerable)),
        "correct_not_found": round(100 * empty / len(absent)),
        "seconds_p50": round(statistics.median(times), 3),
        "seconds_p95": round(times[int(0.95 * (len(times) - 1))], 3),
    }


VARIANTS: dict[str, dict[str, object]] = {
    "as in 0.3.1": {},
    "pool of 100": {"POOL": 100},
    "reranker's order": {"ORDER_BY_RERANKER": True},
    "pool 100, rerank 60, reranker's order": {
        "POOL": 100,
        "RERANKED": 60,
        "ORDER_BY_RERANKER": True,
    },
}
"""Ways of choosing passages, measured at both sizes (one at a time)."""


def with_variant(settings: dict[str, object]) -> dict[str, object]:
    """Apply a variant's constants to AskQuestion's module; returns the old values."""
    old = {name: getattr(ask_module, name) for name in settings}
    for name, value in settings.items():
        setattr(ask_module, name, value)
    return old


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--embedder", choices=("local", "fake"), default="local")
    parser.add_argument("--home", type=Path, default=Path(".eval/scale-home"))
    parser.add_argument("--models", type=Path, default=Path(".eval/models"))
    parser.add_argument("--out", type=Path, default=Path(".eval"))
    args = parser.parse_args(argv)

    embedder = embedder_for(args.embedder, args.models)
    reranker = LocalReranker(args.models) if args.embedder == "local" else None
    items = build_library(args.home, embedder)
    asked = [q for q in questions(items) if q.kind != "broad"]
    rows: dict[str, dict[str, dict[str, object]]] = {name: {} for name in VARIANTS}

    def measure_all(size: str) -> None:
        for name, constants in VARIANTS.items():
            old = with_variant(constants)
            try:
                rows[name][size] = measure(args.home, embedder, asked, reranker)
            finally:
                with_variant(old)
            print(size, name, json.dumps(rows[name][size]), flush=True)

    measure_all("1x")
    start = time.perf_counter()
    add_items(args.home, embedder, fillers(items))
    added_seconds = round(time.perf_counter() - start)
    measure_all("10x")
    database = sum(f.stat().st_size for f in args.home.rglob("*.db*") if f.is_file())
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_mb = round(peak / (1e6 if sys.platform == "darwin" else 1e3))

    decider = "local reranker, balanced" if reranker else "similarity cut-off, balanced"
    first = next(iter(rows.values()))
    lines = [
        f"# The benchmark at ten times the size ({embedder.name}, {decider})\n",
        f"{len(asked)} questions (broad ones left out; see scale.py); "
        f"{first['1x']['items']} articles and posts, then {first['10x']['items']}. "
        'Answerable found / correctly "not found" / median seconds per question.\n',
        "| Choosing passages | 1x | 10x |",
        "|---|---:|---:|",
    ]
    for name, sizes in rows.items():
        cells = [
            f"{r['answerable_found']}% / {r['correct_not_found']}% / {r['seconds_p50']} s"
            for r in (sizes["1x"], sizes["10x"])
        ]
        lines.append(f"| {name} | {cells[0]} | {cells[1]} |")
    lines += [
        "",
        f"Adding the 1,000: {added_seconds} s; index {round(database / 1e6, 1)} MB; peak "
        f"memory {peak_mb} MB.",
    ]
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "scale.md").write_text("\n".join(lines) + "\n", "utf-8")
    (args.out / "scale.json").write_text(json.dumps(rows, indent=2), "utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
