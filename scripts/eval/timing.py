"""How long the local models take per question, on this machine.

    PYTHONPATH=. uv run python scripts/eval/timing.py

Times one query embedding per search model and one reranking of 30 and of 40 passages of
typical length per reranker, each the median of several runs after a warm-up.
"""

from __future__ import annotations

import statistics
import sys
import time
from collections.abc import Callable
from pathlib import Path

from postloom.adapters.llm.local_embeddings import LocalEmbeddings
from postloom.adapters.llm.local_reranker import ACCURATE_RERANKER, LIGHT_RERANKER, LocalReranker
from scripts.eval.library import plan

MODELS = Path(".eval/models")
EMBEDDERS = (
    "BAAI/bge-small-en-v1.5",
    "BAAI/bge-base-en-v1.5",
    "snowflake/snowflake-arctic-embed-m",
)


def median_seconds(run: Callable[[], object], times: int = 7) -> float:
    run()
    found: list[float] = []
    for _ in range(times):
        start = time.perf_counter()
        run()
        found.append(time.perf_counter() - start)
    return round(statistics.median(found), 3)


def main() -> int:
    passages = [it.body[:1200] for it in plan()][:40]
    question = "What similarity cut-off did we pick for treating two questions as the same?"
    for name in EMBEDDERS:
        embedder = LocalEmbeddings(MODELS, name)
        seconds = median_seconds(lambda e=embedder: e.embed_query(question))
        print(f"TIMING embed-query {name} {seconds} s")
    for name in (LIGHT_RERANKER, ACCURATE_RERANKER):
        reranker = LocalReranker(MODELS, name)
        for n in (30, 40):
            seconds = median_seconds(lambda r=reranker, k=n: r.scores(question, passages[:k]), 5)
            print(f"TIMING rerank-{n} {name} {seconds} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
