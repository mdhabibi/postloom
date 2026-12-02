"""Which local models find the right source best? One configuration per run.

    PYTHONPATH=. uv run python scripts/eval/models.py \
        --embedder BAAI/bge-base-en-v1.5 --reranker BAAI/bge-reranker-v2-m3-int8 --read 60

Builds the benchmark library with the given search model, then for every question records
what would be given if "not found" let it through, the reranker's best score and the time
taken, at 1x and at 10x the size (scripts/eval/scale.py). Any "not found" bar can then be
scored afterwards (`MODELROW` lines). Broad questions are left out, as in scale.py.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import replace
from pathlib import Path

import postloom.application.use_cases.ask_question as ask_module
from postloom.adapters.llm.local_embeddings import LocalEmbeddings
from postloom.adapters.llm.local_reranker import LocalReranker
from postloom.bootstrap import build_container
from postloom.settings import Settings
from scripts.eval import heldout
from scripts.eval.library import Question, add_items, build_library, questions
from scripts.eval.run import GateRecorder
from scripts.eval.scale import fillers
from tests.fakes import FakeChat


def rows(
    home: Path, embedder: LocalEmbeddings, reranker: LocalReranker, asked: list[Question]
) -> list[dict[str, object]]:
    recorder = GateRecorder(reranker)
    settings = replace(Settings.load(home), reranking=True)
    out: list[dict[str, object]] = []
    with build_container(settings, embedder=embedder, chat=FakeChat(), reranker=recorder) as c:
        ask = c.ask_question()
        ask.sources(asked[0].text)  # load the models before timing
        for q in asked:
            recorder.top = None
            start = time.perf_counter()
            given = sorted({s.article_id for s in ask.sources(q.text) if s.article_id})
            seconds = time.perf_counter() - start
            out.append(
                {
                    "kind": q.kind,
                    "gold": sorted(q.gold),
                    "given": given,
                    "top_score": recorder.top[0] if recorder.top else None,
                    "seconds": round(seconds, 3),
                }
            )
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--embedder", required=True)
    parser.add_argument("--reranker", required=True)
    parser.add_argument("--read", type=int, default=30, help="Passages the reranker reads.")
    parser.add_argument("--home", type=Path, default=Path(".eval/models-home"))
    parser.add_argument("--models", type=Path, default=Path(".eval/models"))
    args = parser.parse_args(argv)

    ask_module.READ_OVERRIDE = args.read
    embedder = LocalEmbeddings(args.models, args.embedder)
    reranker = LocalReranker(args.models, args.reranker)
    start = time.perf_counter()
    items = build_library(args.home, embedder)
    print(f"BUILD 1x {round(time.perf_counter() - start)} s", flush=True)
    asked = [q for q in questions(items) if q.kind != "broad"]
    held = [q for q in heldout.load(items) if q.kind != "broad"]
    for size in ("1x", "10x"):
        if size == "10x":
            start = time.perf_counter()
            add_items(args.home, embedder, fillers(items))
            print(f"BUILD 10x {round(time.perf_counter() - start)} s", flush=True)
        for label, group in (("benchmark", asked), ("heldout", held)):
            for row in rows(args.home, embedder, reranker, group):
                row |= {"size": size, "set": label}
                print("MODELROW " + json.dumps(row), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
