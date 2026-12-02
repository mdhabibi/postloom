"""Where the right source gets lost, stage by stage, at 1x and 10x the library size.

    PYTHONPATH=. uv run python scripts/eval/stages.py --embedder local --out .eval

For every answerable question (broad ones aside), follows the right article or post
through postloom's retrieval: is it among the 200 closest passages by meaning, in the
fused candidate pool, among the candidates the reranker reads, how the reranker ranks
it, and whether it is finally given to the model. The stage where most are lost is the
one to fix.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import postloom.application.use_cases.ask_question as ask_module
from postloom.adapters.llm.local_reranker import LocalReranker
from postloom.application.ports.embeddings import EmbeddingProvider
from postloom.application.ports.reranker import Reranker
from postloom.bootstrap import build_container
from postloom.settings import Settings
from scripts.eval.library import Question, add_items, build_library, questions
from scripts.eval.run import embedder_for
from scripts.eval.scale import fillers
from tests.fakes import FakeChat

DEEP = 200


def stages(
    home: Path, embedder: EmbeddingProvider, asked: list[Question], reranker: Reranker | None
) -> list[dict[str, object]]:
    settings = replace(Settings.load(home), reranking=reranker is not None)
    rows: list[dict[str, object]] = []
    with build_container(settings, embedder=embedder, chat=FakeChat(), reranker=reranker) as c:
        ask = c.ask_question()
        for q in asked:
            vector = embedder.embed_query(q.text)
            deep = c.search_index.vector_search(vector, embedder.name, DEEP)
            deep_items: list[str] = []
            for hit in deep:
                item = ask_module.article_for(c.repository, hit.node)
                if item is not None and item not in deep_items:
                    deep_items.append(item)
            pool = ask._candidates([q.text], None)  # pyright: ignore[reportPrivateUsage]
            pool_items = [cand.item for cand in pool]
            read = pool[: reranker.reads if reranker else ask_module.RERANKED]
            reranked: list[str] = []
            if reranker is not None and read:
                scores = reranker.scores(
                    q.text, [ask_module.statements(cand.text) for cand in read]
                )
                order = sorted(range(len(read)), key=scores.__getitem__, reverse=True)
                for i in order:
                    if read[i].item not in reranked:
                        reranked.append(read[i].item)
            given = {s.article_id for s in ask.sources(q.text) if s.article_id is not None}
            rows.append(
                {
                    "kind": q.kind,
                    "question": q.text,
                    "deep_rank": _rank(deep_items, q.gold),
                    "pool_rank": _rank(list(dict.fromkeys(pool_items)), q.gold),
                    "read": any(cand.item in q.gold for cand in read),
                    "reranked_rank": _rank(reranked, q.gold),
                    "given": bool(given & q.gold),
                    "nothing_given": not given,
                }
            )
    return rows


def _rank(items: list[str], gold: frozenset[str]) -> int | None:
    """1-based rank of the first right item, or None."""
    return next((n for n, item in enumerate(items, start=1) if item in gold), None)


Row = dict[str, Any]


def summary(rows: list[Row]) -> dict[str, object]:
    n = len(rows)

    def share(test: Callable[[Row], bool]) -> int:
        return round(100 * sum(1 for r in rows if test(r)) / n)

    lost: Counter[str] = Counter()
    for r in rows:
        if r["given"]:
            continue
        if r["nothing_given"]:
            lost["said 'not found'"] += 1
        elif r["deep_rank"] is None:
            lost["not in the 200 closest by meaning"] += 1
        elif r["pool_rank"] is None:
            lost["not in the fused pool"] += 1
        elif not r["read"]:
            lost["in the pool, not among those the reranker reads"] += 1
        else:
            lost["read, but not chosen"] += 1
    return {
        "questions": n,
        "in 200 closest by meaning": share(lambda r: r["deep_rank"] is not None),
        "in top 10 by meaning": share(lambda r: (r["deep_rank"] or 999) <= 10),
        "in fused pool": share(lambda r: r["pool_rank"] is not None),
        "read by reranker": share(lambda r: r["read"]),
        "reranker puts it first": share(lambda r: r["reranked_rank"] == 1),
        "reranker top 3": share(lambda r: (r["reranked_rank"] or 999) <= 3),
        "given": share(lambda r: r["given"]),
        "lost at": dict(lost.most_common()),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--embedder", choices=("local", "fake"), default="local")
    parser.add_argument("--home", type=Path, default=Path(".eval/stages-home"))
    parser.add_argument("--models", type=Path, default=Path(".eval/models"))
    parser.add_argument("--out", type=Path, default=Path(".eval"))
    args = parser.parse_args(argv)

    embedder = embedder_for(args.embedder, args.models)
    reranker = LocalReranker(args.models) if args.embedder == "local" else None
    items = build_library(args.home, embedder)
    asked = [q for q in questions(items) if q.gold and q.kind != "broad"]
    out: dict[str, object] = {}
    rows = stages(args.home, embedder, asked, reranker)
    out["1x"] = summary(rows)
    for r in rows:
        print("STAGE1 " + json.dumps(r, ensure_ascii=False))
    print("1x", json.dumps(out["1x"]), flush=True)
    add_items(args.home, embedder, fillers(items))
    rows = stages(args.home, embedder, asked, reranker)
    out["10x"] = summary(rows)
    for r in rows:
        print("STAGE10 " + json.dumps(r, ensure_ascii=False))
    print("10x", json.dumps(out["10x"]), flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "stages.json").write_text(json.dumps(out, indent=2), "utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
