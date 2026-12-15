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
from postloom.adapters.llm.local_reranker import MULTILINGUAL_RERANKER, LocalReranker
from postloom.application.ports.reranker import Reranker
from postloom.bootstrap import build_container
from postloom.settings import Settings, Strictness
from scripts.eval.corpus import THEMES, UNANSWERABLE
from scripts.eval.library import Item, Question, build_library
from scripts.eval.run import GateRecorder
from tests.fakes import FakeChat

MULTILINGUAL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
LANGUAGES = Path(__file__).with_name("languages.toml")
WRITTEN = Path(__file__).with_name("lang-heldout.toml")
"""German and Persian questions written in those languages by a separate writer, from the
library alone (0.7.0); also questions about people, scored by answers.py --hops."""
WRITTEN_SEALED = Path(__file__).with_name("lang-sealed.toml")
"""The same writer's second set: scored once, when the 0.7.0 work is final (--unseal)."""
HOP_KINDS = ("people", "organisations", "subjects", "none")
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


def load_written(items: list[Item], path: Path) -> dict[str, list[Question]]:
    """The ordinary questions (not those about people) of a written set, per language.
    Errors name a question by number only, so a sealed set stays unread."""
    if not path.exists():
        return {}
    by_ref = {item.ref: item for item in items}
    out: dict[str, list[Question]] = {}
    for n, entry in enumerate(tomllib.loads(path.read_text("utf-8")).get("question", []), 1):
        kind = str(entry.get("kind", ""))
        if kind in HOP_KINDS:
            continue
        lang = str(entry.get("lang", ""))
        answers = [str(a).strip().upper() for a in entry.get("answers", [])]
        if lang not in CODES or any(a not in by_ref for a in answers):
            raise ValueError(f"{path.name}: question {n} has an unknown language or item.")
        gold = frozenset(by_ref[a].id or a for a in answers)
        out.setdefault(lang, []).append(Question(kind or "fact", str(entry["text"]), gold))
    return out


def score(
    home: Path,
    embedder: LocalEmbeddings,
    asked: list[Question],
    reranker: Reranker | None = None,
    strictness: Strictness = "balanced",
    chat_model: str | None = None,
) -> tuple[int, int]:
    """(answerable found %, correct "not found" %). With ``chat_model``, questions go
    through that Ollama model where postloom calls one (translation, planning)."""
    settings = replace(Settings.load(home), reranking=False, strictness=strictness)
    chat = FakeChat()
    if chat_model is not None:
        settings = replace(
            settings,
            provider="ollama",
            models={task: chat_model for task in ("extraction", "comments", "chat", "reply")},
        )
    found = empty = 0
    answerable = [q for q in asked if q.gold]
    absent = len(asked) - len(answerable)
    if not asked:
        return 0, 0
    with build_container(
        settings, embedder=embedder, reranker=reranker, chat=chat if chat_model is None else None
    ) as c:
        ask = c.ask_question()
        for q in asked:
            given = {s.article_id or "overview" for s in ask.sources(q.text)}
            if chat_model is not None and q.kind != "sealed":
                row = {"q": q.text, "gold": sorted(q.gold), "given": sorted(given)}
                print("LANGQ " + json.dumps(row, ensure_ascii=False), flush=True)
            if q.gold:
                found += bool(given & q.gold)
            else:
                empty += not given
    return (
        round(100 * found / len(answerable)) if answerable else 0,
        round(100 * empty / absent) if absent else 0,
    )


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
            given = sorted({s.article_id or "overview" for s in ask.sources(q.text)})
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


def compare(models: Path, chat_model: str, unseal: bool, out: Path) -> str:
    """0.6.0's way (multilingual search, nothing translated) against 0.7.0's (the question
    translated by the chat model, then the default English search), on the benchmark's
    questions in German and Persian and on the separate writer's."""
    from postloom.application.use_cases import ask_question

    english = LocalEmbeddings(models)
    multilingual = LocalEmbeddings(models, MULTILINGUAL)
    english_items = build_library(out / "languages-english-home", english)
    multi_items = build_library(out / "languages-multi-home", multilingual)
    ways = {
        "0.6.0: multilingual search": (
            out / "languages-multi-home",
            multilingual,
            multi_items,
            LocalReranker(models, MULTILINGUAL_RERANKER),
            False,
        ),
        "0.7.0: translated, then English search": (
            out / "languages-english-home",
            english,
            english_items,
            LocalReranker(models),
            True,
        ),
    }
    sets: list[tuple[str, Path | None]] = [("Benchmark, translated (40)", None)]
    sets += [("Held out, written (14)", WRITTEN)] if WRITTEN.exists() else []
    if unseal and WRITTEN_SEALED.exists():
        sets.append(("Sealed, written (14)", WRITTEN_SEALED))
    lines = [
        "# In other languages: 0.6.0 against 0.7.0\n",
        f'Answerable found / correctly "not found". Translation by {chat_model}.\n',
        "| Way | Questions | German | Persian |",
        "|---|---|---:|---:|",
    ]
    for way, (home, embedder, items, reranker, translate) in ways.items():
        ask_question.TRANSLATE_QUESTIONS = translate
        for name, path in sets:
            asked = load(items) if path is None else load_written(items, path)
            if path == WRITTEN_SEALED:
                asked = {k: [replace(q, kind="sealed") for q in v] for k, v in asked.items()}
            cells: list[str] = []
            for code in ("de", "fa"):
                f, e = score(home, embedder, asked.get(code, []), reranker, chat_model=chat_model)
                cells.append(f"{f}% / {e}%")
            lines.append(f"| {way} | {name} | {' | '.join(cells)} |")
            print(lines[-1], flush=True)
    ask_question.TRANSLATE_QUESTIONS = True
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path(".eval/languages-home"))
    parser.add_argument("--models", type=Path, default=Path(".eval/models"))
    parser.add_argument("--out", type=Path, default=Path(".eval"))
    args = parser.parse_args(argv)

    from postloom.application.use_cases import ask_question

    # No chat model here: questions are searched as asked, as with "Many languages" alone.
    # The comparison with translation is compare(), run by answers.py --languages.
    ask_question.TRANSLATE_QUESTIONS = False
    embedder = LocalEmbeddings(args.models, MULTILINGUAL)
    items = build_library(args.home, embedder)
    asked = load(items)
    deciders: dict[str, Reranker | None] = {
        "similarity cut-off (0.3)": None,
        "multilingual reranker (0.4)": LocalReranker(args.models, MULTILINGUAL_RERANKER),
    }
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
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "languages.md").write_text("\n".join(lines) + "\n", "utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
