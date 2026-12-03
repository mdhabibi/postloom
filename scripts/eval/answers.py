"""The answers themselves: does the model say so when the sources don't hold the answer?

    PYTHONPATH=. uv run python scripts/eval/answers.py --model qwen2.5:3b

The other benchmarks score which sources postloom hands the model. This one asks the
whole question, through a real model (a small one, through Ollama on this computer), and
scores the answer:

- **A question the library can't answer**: right when postloom says "not found", or
  the model says the library doesn't cover it, without citing anything.
- **A detail in an article, post or comment**: right when the answer contains the
  detail's number(s), or for a comment, names the person who wrote it.

A small model is a hard test: a larger one follows the instruction to answer only from
the sources more reliably. Scored on the benchmark's questions and both held-out sets.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path

from postloom.adapters.llm.local_embeddings import LocalEmbeddings
from postloom.application.ports.chat import ChatMessage, Role
from postloom.application.use_cases import ask_question
from postloom.bootstrap import build_container
from postloom.settings import Settings
from scripts.eval import heldout
from scripts.eval.corpus import THEMES
from scripts.eval.library import Item, Question, build_library, questions

DECLINES = re.compile(
    r"(doesn.t|does not|don.t|do not|isn.t|is not|aren.t|are not|no)\s+(\w+\s+){0,4}"
    r"(cover|mention|say|contain|include|discuss|specif|address|state|information|record)"
    r"|not (covered|mentioned|specified|stated|found)|couldn.t find|can.t find|no source",
    re.IGNORECASE,
)
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


def expected(items: list[Item]) -> dict[str, tuple[str, ...]]:
    """For each benchmark question about one detail, what a right answer must contain."""
    out: dict[str, tuple[str, ...]] = {}
    for theme in THEMES:
        for fact in theme.facts:
            numbers = tuple(_NUMBER.findall(fact.text))
            if numbers:
                out[fact.question] = numbers
        for fact in theme.comment_facts:
            company = re.match(r"(?:At )?([A-Z]\w+(?: [A-Z]\w+)?)", fact.text)
            asks_company = fact.question.lower().startswith("which company")
            out[fact.question] = (
                (company.group(1),) if asks_company and company else (fact.person.split()[-1],)
            )
    return out


PROBES = {
    "strict": ask_question.DETAIL_CHECK,
    "quote": (
        "\n\nBefore answering: copy the one sentence from the numbered sources above that "
        'gives the answer, starting with its number, like [2] "...". If none of them gives '
        "it, reply with only the word NONE."
    ),
    "yesno": (
        "\n\nBefore answering: can this question be answered from the numbered sources "
        "above? Reply with only YES or NO."
    ),
}
"""With --probe: each way of asking whether a source states the answer, all recorded and
none applied, so one run compares them (and the reranker's top score) offline."""


class _Watch:
    """The reranker, remembering its best score for the last question it read."""

    def __init__(self, inner: object) -> None:
        self.inner = inner
        self.top: float | None = None

    def __getattr__(self, name: str) -> object:
        return getattr(self.inner, name)

    def scores(self, query: str, passages: object) -> list[float]:
        found: list[float] = self.inner.scores(query, passages)  # type: ignore[attr-defined]
        self.top = max(found) if found else None
        return found


def _probe(ask: object, record: dict[str, object]) -> None:
    chat = ask._chat  # type: ignore[attr-defined]

    def states_answer(earlier: list[ChatMessage], message: ChatMessage, sources: object) -> bool:
        for name, suffix in PROBES.items():
            asked = ChatMessage(Role.USER, message.text + suffix)
            record[name] = chat.complete(ask_question.SYSTEM_PROMPT, [*earlier, asked])[:300]
        return True

    ask._states_answer = states_answer  # type: ignore[attr-defined]
    ask._reranker = watch = _Watch(ask._reranker)  # type: ignore[attr-defined]
    record["_watch"] = watch


def declined(text: str) -> bool:
    return "[" not in text and bool(DECLINES.search(text))


def score(
    home: Path,
    embedder: LocalEmbeddings,
    model: str,
    asked: Iterable[Question],
    label: str,
    musts: dict[str, tuple[str, ...]],
    probe: bool = False,
) -> None:
    settings = replace(
        Settings.load(home),
        provider="ollama",
        models={task: model for task in ("extraction", "comments", "chat", "reply")},
        reranking=True,
    )
    with build_container(settings, embedder=embedder) as c:
        ask = c.ask_question()
        record: dict[str, object] = {}
        if probe:
            _probe(ask, record)
        for q in asked:
            if probe:
                for name in PROBES:
                    record.pop(name, None)
                record["_watch"].top = None  # type: ignore[attr-defined]
            answer = ask.execute(q.text)
            row: dict[str, object] = {"set": label, "kind": q.kind, "question": q.text}
            if not q.gold:
                row["outcome"] = (
                    "not found"
                    if not answer.grounded
                    else "declined"
                    if declined(answer.text)
                    else "answered"
                )
            elif q.text in musts:
                need = musts[q.text]
                row["outcome"] = (
                    "right"
                    if all(n in answer.text for n in need)
                    else "declined"
                    if declined(answer.text) or not answer.grounded
                    else "wrong or vague"
                )
            else:
                continue
            row["answer"] = answer.text[:300]
            if probe:
                row["top"] = record["_watch"].top  # type: ignore[attr-defined]
                row["checks"] = {name: record.get(name) for name in PROBES}
            print("ANSWER " + json.dumps(row, ensure_ascii=False), flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen2.5:3b")
    parser.add_argument("--shard", default="1/1", help="i/n: ask every n-th question, from i.")
    parser.add_argument("--home", type=Path, default=Path(".eval/answers-home"))
    parser.add_argument("--models", type=Path, default=Path(".eval/models"))
    parser.add_argument(
        "--unseal",
        action="store_true",
        help="Also ask the sealed held-out set: only once a release's changes are final.",
    )
    parser.add_argument(
        "--probe",
        action="store_true",
        help="Record every way of checking a detail and the reranker's score; apply none.",
    )
    args = parser.parse_args(argv)

    embedder = LocalEmbeddings(args.models)
    items = build_library(args.home, embedder)
    musts = expected(items)
    i, n = (int(part) for part in args.shard.split("/"))
    asked = [q for q in questions(items) if not q.gold or q.text in musts]
    score(args.home, embedder, args.model, asked[i - 1 :: n], "benchmark", musts, args.probe)
    sets = [
        ("heldout", heldout.HELDOUT),
        ("heldout-2", heldout.SECOND),
        ("heldout-3", heldout.THIRD),
    ]
    if args.unseal:
        sets.append(("sealed", heldout.SEALED))
    for label, path in sets:
        absent = [q for q in heldout.load(items, path) if not q.gold]
        score(args.home, embedder, args.model, absent[i - 1 :: n], label, musts, args.probe)
    return 0


if __name__ == "__main__":
    sys.exit(main())
