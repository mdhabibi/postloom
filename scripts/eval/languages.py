"""The benchmark in other languages: German and Persian questions about the English library.

    PYTHONPATH=. uv run python scripts/eval/languages.py --out .eval

Builds the benchmark library with postloom's multilingual search model
(paraphrase-multilingual-MiniLM-L12-v2), then asks 40 of its questions in English,
German and Persian (scripts/eval/languages.toml): 30 with an answer, 10 without. It
measures what a user who picks "Many languages" in Settings gets, with each way of
deciding "not found" that works across languages.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import tomllib
from dataclasses import replace
from pathlib import Path

from postloom.adapters.llm.local_embeddings import LocalEmbeddings
from postloom.adapters.llm.local_reranker import LocalReranker
from postloom.application.ports.reranker import Reranker
from postloom.bootstrap import build_container
from postloom.settings import Settings, Strictness
from scripts.eval.corpus import THEMES, UNANSWERABLE
from scripts.eval.library import Item, Question, build_library
from scripts.eval.run import GateRecorder
from tests.fakes import FakeChat

MULTILINGUAL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
LANGUAGES = Path(__file__).with_name("languages.toml")
CODES = {"en": "English", "de": "German", "fa": "Persian"}


def load(items: list[Item], path: Path = LANGUAGES) -> dict[str, list[Question]]:
    """The questions per language, English being the benchmark's own wording."""
    by_theme = {t.key: t for t in THEMES}
    out: dict[str, list[Question]] = {code: [] for code in CODES}
    absent = iter(UNANSWERABLE[8:18])
    for entry in tomllib.loads(path.read_text("utf-8"))["question"]:
        kind, *rest = str(entry["of"]).split(":")
        if kind == "absent":
            english, gold = next(absent), frozenset[str]()
        else:
            theme, n = by_theme[rest[0]], int(rest[1])
            mine = [it for it in items if it.theme is theme]
            if kind == "fact":
                english = theme.facts[n].question
                holder = next(it for it in mine if n in it.facts)
            else:
                english = theme.comment_facts[n].question
                holder = next(it for it in mine if n in it.comment_facts)
            gold = frozenset({holder.id})
        out["en"].append(Question(kind, english, gold))
        out["de"].append(Question(kind, str(entry["de"]), gold))
        out["fa"].append(Question(kind, str(entry["fa"]), gold))
    return out


def score(
    home: Path,
    embedder: LocalEmbeddings,
    asked: list[Question],
    reranker: Reranker | None = None,
    strictness: Strictness = "balanced",
) -> tuple[int, int]:
    """(answerable found %, correct "not found" %)."""
    settings = replace(Settings.load(home), reranking=False, strictness=strictness)
    found = empty = 0
    answerable = [q for q in asked if q.gold]
    with build_container(settings, embedder=embedder, chat=FakeChat(), reranker=reranker) as c:
        ask = c.ask_question()
        for q in asked:
            given = {s.article_id for s in ask.sources(q.text) if s.article_id is not None}
            if q.gold:
                found += bool(given & q.gold)
            else:
                empty += not given
    absent = len(asked) - len(answerable)
    return round(100 * found / len(answerable)), round(100 * empty / absent)


MULTILINGUAL_RERANKER = "BAAI/bge-reranker-v2-m3-int8"
"""Apache-2.0, ~570 MB: the candidate for deciding "not found" in other languages."""


def gate_rows(
    home: Path, embedder: LocalEmbeddings, asked: list[Question], reranker: Reranker
) -> list[dict[str, object]]:
    """Per question: what would be given with no gate, the best similarity (the cut-off's
    evidence), the best reranker score, and the seconds the reranker took."""
    recorder = GateRecorder(reranker)
    settings = replace(Settings.load(home), reranking=True)
    rows: list[dict[str, object]] = []
    with build_container(settings, embedder=embedder, chat=FakeChat(), reranker=recorder) as c:
        ask = c.ask_question()
        ask.sources(asked[0].text)  # load the model before timing
        for q in asked:
            recorder.top = None
            start = time.perf_counter()
            given = sorted({s.article_id for s in ask.sources(q.text) if s.article_id})
            seconds = time.perf_counter() - start
            vector = embedder.embed_query(q.text)
            hits = c.search_index.vector_search(vector, embedder.name, 1)
            rows.append(
                {
                    "kind": q.kind,
                    "question": q.text,
                    "gold": sorted(q.gold),
                    "given": given,
                    "top_similarity": hits[0].score if hits else None,
                    "top_score": recorder.top[0] if recorder.top else None,
                    "seconds": round(seconds, 3),
                }
            )
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path(".eval/languages-home"))
    parser.add_argument("--models", type=Path, default=Path(".eval/models"))
    parser.add_argument("--out", type=Path, default=Path(".eval"))
    args = parser.parse_args(argv)

    embedder = LocalEmbeddings(args.models, MULTILINGUAL)
    items = build_library(args.home, embedder)
    asked = load(items)
    deciders: dict[str, Reranker | None] = {"similarity cut-off": None}
    lines = [
        "# The benchmark in other languages (multilingual search)\n",
        "40 questions each (30 with an answer, 10 without) about the English library. "
        'Answerable found / correctly "not found".\n',
        '| Decides "not found" | ' + " | ".join(CODES.values()) + " |",
        "|---|" + "---:|" * len(CODES),
    ]
    rows: dict[str, dict[str, tuple[int, int]]] = {}
    for label, reranker in deciders.items():
        rows[label] = {code: score(args.home, embedder, asked[code], reranker) for code in CODES}
        cells = " | ".join(f"{f}% / {e}%" for f, e in rows[label].values())
        lines.append(f"| {label} | {cells} |")
        print(label, json.dumps(rows[label]), flush=True)
    candidate = LocalReranker(args.models, MULTILINGUAL_RERANKER)
    for code in CODES:
        for row in gate_rows(args.home, embedder, asked[code], candidate):
            print(f"LANGGATE {code} " + json.dumps(row, ensure_ascii=False), flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "languages.md").write_text("\n".join(lines) + "\n", "utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
