"""Measure how well postloom finds the sources for questions about a year of writing.

    PYTHONPATH=. uv run python scripts/eval/run.py --embedder local --out eval-results

It builds the benchmark library (scripts/eval/library.py), asks every question the way
the app's search box does for the whole library, and scores the sources postloom would
give the model: no model is called, so the numbers measure retrieval alone, and they are
the same on every run.

For each question the right sources are known, because the library was written with the
answer in them. Scores:

- found: at least one right source is among those given to the model;
- recall: the share of right sources given (for questions with several);
- complete: every right source given;
- first: how high the first right source ranks (1 is best);
- absent questions: "nothing found" is the right answer, so they score when no article
  or post is given at all.
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from postloom.adapters.llm.local_answer_checker import LocalAnswerChecker
from postloom.adapters.llm.local_reranker import LocalReranker
from postloom.application.ports.embeddings import EmbeddingProvider
from postloom.application.ports.reranker import Reranker
from postloom.application.ports.search_index import ChunkHit
from postloom.application.use_cases.search_content import article_for
from postloom.bootstrap import Container, build_container
from postloom.domain.text import plain_letters
from postloom.settings import STRICTNESS, Settings, Strictness
from scripts.eval import heldout
from scripts.eval.library import Question, build_library, people_questions, questions
from tests.fakes import FakeChat, FakeEmbedder

KINDS = {
    "fact": "A detail in one article or post",
    "comment": "A detail in one comment",
    "when": "A subject in one month",
    "broad": "A subject across all comments",
    "absent": "Not in the library",
    "person": "What a person said",
    "org": "What people from an organisation said",
}


@dataclass(frozen=True)
class Result:
    question: Question
    given: tuple[str, ...]
    """Articles and posts given to the model, in order, without repeats."""
    vector_rank: int | None = None
    """Where the first right item ranks in plain vector search (top 50), before cut-offs."""
    vector_score: float | None = None
    keyword_rank: int | None = None
    """The same for keyword search."""

    @property
    def right(self) -> list[str]:
        return [g for g in self.given if g in self.question.gold]

    @property
    def found(self) -> bool:
        return bool(self.right) if self.question.gold else not self.given

    @property
    def recall(self) -> float:
        gold = self.question.gold
        return len(self.right) / len(gold) if gold else float(not self.given)

    @property
    def complete(self) -> bool:
        return set(self.question.gold) <= set(self.given) and (
            bool(self.question.gold) or not self.given
        )

    @property
    def first(self) -> int | None:
        for rank, item in enumerate(self.given, start=1):
            if item in self.question.gold:
                return rank
        return None


ANSWER_CHECKED = 5
"""How many of the reranker's best passages the answer check reads."""


class GateRecorder:
    """Wraps a reranker: lets every question through to selection, and records the best
    score and passage it saw, so any "not found" threshold can be scored afterwards."""

    def __init__(self, inner: Reranker, checker: LocalAnswerChecker | None = None) -> None:
        self._inner = inner
        self._checker = checker
        self.top: tuple[float, str] | None = None
        self.answer: tuple[float, str] | None = None
        """The answer check's best margin over the reranker's top passages, and where."""

    @property
    def name(self) -> str:
        return self._inner.name

    @property
    def relevant_score(self) -> float:
        return float("-inf")

    def scores(self, query: str, passages: Sequence[str]) -> list[float]:
        scores = self._inner.scores(query, passages)
        if scores:
            best = max(range(len(scores)), key=scores.__getitem__)
            self.top = (scores[best], passages[best])
            if self._checker is not None:
                order = sorted(range(len(scores)), key=scores.__getitem__, reverse=True)
                top = [passages[i] for i in order[:ANSWER_CHECKED]]
                margins = self._checker.margins(query, top)
                at = max(range(len(margins)), key=margins.__getitem__)
                self.answer = (margins[at], top[at])
        return scores


def gate_rows(
    home: Path,
    embedder: EmbeddingProvider,
    asked: list[Question],
    reranker: Reranker,
    checker: LocalAnswerChecker | None = None,
) -> list[dict[str, object]]:
    """For each question: what would be given if the gate let it through, and the best
    reranker score and passage (the gate's evidence), and the answer check's."""
    recorder = GateRecorder(reranker, checker)
    rows: list[dict[str, object]] = []
    settings = replace(Settings.load(home), reranking=True)
    with build_container(settings, embedder=embedder, chat=FakeChat(), reranker=recorder) as c:
        ask = c.ask_question()
        for q in asked:
            recorder.top = None
            recorder.answer = None
            given: list[str] = []
            for source in ask.sources(q.text):
                if source.article_id is not None and source.article_id not in given:
                    given.append(source.article_id)
            score, passage = recorder.top or (None, "")
            rows.append(
                {
                    "kind": q.kind,
                    "question": q.text,
                    "gold": sorted(q.gold),
                    "given": given,
                    "top_score": score,
                    "top_passage": passage[:160],
                    "answer_margin": recorder.answer[0] if recorder.answer else None,
                    "answer_passage": recorder.answer[1][:160] if recorder.answer else "",
                }
            )
    return rows


def embedder_for(name: str, models: Path) -> EmbeddingProvider:
    if name == "fake":
        return FakeEmbedder()
    from postloom.adapters.llm.local_embeddings import LocalEmbeddings

    model = "BAAI/bge-small-en-v1.5" if name == "local" else name
    return LocalEmbeddings(models, model)


def measure(
    home: Path,
    embedder: EmbeddingProvider,
    asked: list[Question],
    reranker: Reranker | None,
    strictness: Strictness = "balanced",
) -> list[Result]:
    results: list[Result] = []
    settings = replace(Settings.load(home), reranking=reranker is not None, strictness=strictness)
    with build_container(settings, embedder=embedder, chat=FakeChat(), reranker=reranker) as c:
        ask = c.ask_question()
        for q in asked:
            given: list[str] = []
            for source in ask.sources(q.text):
                if source.article_id is not None and source.article_id not in given:
                    given.append(source.article_id)
            # Where the right items sit before any cut-off, to see what ranking could gain.
            vector = embedder.embed_query(plain_letters(q.text))
            by_vector = _ranked(c, c.search_index.vector_search(vector, embedder.name, 50))
            by_words = _ranked(c, c.search_index.keyword_search(q.text, 50))
            v_rank, v_score = _first(by_vector, q.gold)
            k_rank, _ = _first(by_words, q.gold)
            results.append(Result(q, tuple(given), v_rank, v_score, k_rank))
    return results


def _ranked(c: Container, hits: Sequence[ChunkHit]) -> list[tuple[str, float]]:
    """Items in the order their best passage ranks, with that passage's score."""
    out: list[tuple[str, float]] = []
    for hit in hits:
        item = article_for(c.repository, hit.node)
        if item is not None and item not in [i for i, _ in out]:
            out.append((item, hit.score))
    return out


def _first(
    ranked: list[tuple[str, float]], gold: frozenset[str]
) -> tuple[int | None, float | None]:
    for rank, (item, score) in enumerate(ranked, start=1):
        if item in gold:
            return rank, score
    return None, None


def report(results: list[Result], embedder: str) -> str:
    lines = [
        f"# postloom retrieval benchmark ({embedder})",
        "",
        f"{len(results)} questions about a fictional year of writing: 30 articles, 80 posts "
        "and their comment sections.",
        "",
        "| Questions | n | Found | Recall | Complete | First right source |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for kind, label in KINDS.items():
        group = [r for r in results if r.question.kind == kind]
        if not group:
            continue
        ranks = [r.first for r in group if r.first is not None]
        first = f"{sum(ranks) / len(ranks):.1f}" if ranks else "-"
        lines.append(
            f"| {label} | {len(group)} | {_pct(sum(r.found for r in group), len(group))} | "
            f"{sum(r.recall for r in group) / len(group):.2f} | "
            f"{_pct(sum(r.complete for r in group), len(group))} | {first} |"
        )
    scored = [r for r in results if r.question.kind != "absent"]
    absent = [r for r in results if r.question.kind == "absent"]
    single = [r for r in results if r.question.kind in ("fact", "comment")]
    within = [r.vector_rank for r in single if r.vector_rank is not None]
    lines += [
        "",
        "Before any cut-off, plain vector search ranks the right item for one-source "
        f"questions: first in {_pct(sum(1 for x in within if x == 1), len(single))}, "
        f"top 5 in {_pct(sum(1 for x in within if x <= 5), len(single))}, "
        f"top 20 in {_pct(sum(1 for x in within if x <= 20), len(single))}, "
        f"top 50 in {_pct(len(within), len(single))}. Keyword search alone finds it in the "
        f"top 20 for {_pct(sum(1 for r in single if (r.keyword_rank or 99) <= 20), len(single))}.",
    ]
    lines += [
        "",
        f"Answerable questions found: {_pct(sum(r.found for r in scored), len(scored))}. "
        f"Unanswerable ones correctly empty: "
        f"{_pct(sum(r.found for r in absent), len(absent))}.",
        "",
        "## Misses",
        "",
    ]
    for r in results:
        if not r.complete:
            got = len(r.right)
            where = ""
            if r.vector_rank is not None:
                where = f"; vector rank {r.vector_rank} at {r.vector_score:.3f}"
            if r.keyword_rank is not None:
                where += f"; keyword rank {r.keyword_rank}"
            lines.append(
                f"- [{r.question.kind}] {r.question.text} "
                f"({got} of {len(r.question.gold)} right; {len(r.given)} given{where})"
            )
    found = [r for r in single if r.found and r.vector_score is not None]
    if found:
        scores = sorted(r.vector_score or 0 for r in found)
        lines += [
            "",
            f"Similarity of the right item when found: lowest {scores[0]:.3f}, "
            f"median {scores[len(scores) // 2]:.3f}.",
        ]
    return "\n".join(lines) + "\n"


def _both(results: list[Result]) -> str:
    answerable = [r for r in results if r.question.gold]
    absent = [r for r in results if not r.question.gold]
    found = _pct(sum(r.found for r in answerable), len(answerable))
    empty = _pct(sum(r.found for r in absent), len(absent))
    return f"{found} / {empty}"


def _pct(part: int, whole: int) -> str:
    return f"{100 * part / whole:.0f}%" if whole else "-"


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure postloom's retrieval.")
    parser.add_argument("--embedder", default="fake", help="fake, local, or a FastEmbed model name")
    parser.add_argument("--home", type=Path, default=Path(".eval/home"))
    parser.add_argument("--models", type=Path, default=Path(".eval/models"))
    parser.add_argument("--out", type=Path, default=Path(".eval"))
    parser.add_argument("--heldout", type=Path, default=heldout.HELDOUT)
    parser.add_argument(
        "--unseal",
        action="store_true",
        help="Also score the sealed held-out set: only once a release's changes are final.",
    )
    args = parser.parse_args()
    embedder = embedder_for(args.embedder, args.models)
    started = time.monotonic()
    items = build_library(args.home, embedder)
    asked = questions(items)
    held = heldout.load(items, args.heldout)
    about_people = people_questions(items)
    sealed = heldout.load(items, heldout.SEALED) if args.unseal else []
    print(f"Built the library in {time.monotonic() - started:.0f} s.")
    deciders: dict[str, Reranker | None] = {"similarity cut-off": None}
    if args.embedder == "local":
        deciders["local reranker"] = LocalReranker(args.models)
    variants: list[tuple[str, Reranker | None, Strictness]] = [
        (f"{decider}, {strictness}", reranker, strictness)
        for decider, reranker in deciders.items()
        for strictness in STRICTNESS
    ]
    args.out.mkdir(parents=True, exist_ok=True)
    sections: list[str] = []
    comparison: list[str] = []
    for label, reranker, strictness in variants:
        results = measure(args.home, embedder, asked, reranker, strictness)
        sections.append(report(results, f"{embedder.name}, {label}"))
        if held:
            held_results = measure(args.home, embedder, held, reranker, strictness)
            sections.append(report(held_results, f"{embedder.name}, {label}, held-out"))
            row = f"| {label} | {_both(results)} | {_both(held_results)} |"
            if sealed:
                sealed_results = measure(args.home, embedder, sealed, reranker, strictness)
                sections.append(report(sealed_results, f"{embedder.name}, {label}, sealed"))
                row += f" {_both(sealed_results)} |"
            comparison.append(row)
        if strictness == "balanced":
            people_results = measure(args.home, embedder, about_people, reranker, strictness)
            sections.append(report(people_results, f"{embedder.name}, {label}, about people"))
        rows = [
            {
                "kind": r.question.kind,
                "question": r.question.text,
                "gold": sorted(r.question.gold),
                "given": list(r.given),
                "found": r.found,
                "recall": r.recall,
                "complete": r.complete,
                "first": r.first,
                "vector_rank": r.vector_rank,
                "vector_score": r.vector_score,
                "keyword_rank": r.keyword_rank,
            }
            for r in results
        ]
        name = label.replace(" ", "-")
        (args.out / f"results-{name}.json").write_text(json.dumps(rows, indent=1), "utf-8")
    if args.embedder == "local":
        reranker = deciders["local reranker"]
        assert reranker is not None
        checker = LocalAnswerChecker(args.models)
        for row in gate_rows(args.home, embedder, asked, reranker, checker):
            print("GATE " + json.dumps(row, ensure_ascii=False))
        print(f"ANSWER-CHECKER sha256 {checker.sha256}")
        for row in gate_rows(args.home, embedder, held, reranker, checker):
            print("HELDGATE " + json.dumps(row, ensure_ascii=False))
    if comparison:
        sections.insert(
            0,
            "\n".join(
                [
                    f"# Tuned on vs held out ({len(asked)} and {len(held)} questions)\n",
                    "Answerable found / unanswerable correctly empty. Settings are the shipped "
                    "ones; the held-out questions were never used to choose them.\n",
                    "| Variant | Benchmark | Held out |" + (" Sealed |" if sealed else ""),
                    "|---|---:|---:|" + ("---:|" if sealed else ""),
                    *comparison,
                    "",
                ]
            ),
        )
    text = "\n".join(sections)
    (args.out / "report.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
