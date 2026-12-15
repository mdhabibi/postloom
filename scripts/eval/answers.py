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
from postloom.bootstrap import build_container
from postloom.settings import Settings
from scripts.eval import heldout
from scripts.eval.corpus import THEMES
from scripts.eval.library import Item, Question, build_library, questions

DECLINES = re.compile(
    r"(doesn.t|does not|don.t|do not|isn.t|is not|aren.t|are not|no)\s+(\w+\s+){0,4}"
    r"(cover|mention|say|contain|include|discuss|specif|address|state|information|record"
    r"|provide)|not (covered|mentioned|specified|stated|found|provided)|couldn.t find"
    r"|can.t find|no source",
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


_FIRST_SENTENCE = re.compile(r"(?<=[.!?])\s")


def declined(text: str) -> bool:
    """The model says the sources don't hold the answer: anywhere in an answer that cites
    nothing, or in its first sentence, after which it may name the closest sources ("The
    library does not state which base model we used. The closest is [1], ...")."""
    first = _FIRST_SENTENCE.split(text.strip(), maxsplit=1)[0]
    return bool(DECLINES.search(first)) or ("[" not in text and bool(DECLINES.search(text)))


def score(
    home: Path,
    embedder: LocalEmbeddings,
    model: str,
    asked: Iterable[Question],
    label: str,
    musts: dict[str, tuple[str, ...]],
) -> None:
    settings = replace(
        Settings.load(home),
        provider="ollama",
        models={task: model for task in ("extraction", "comments", "chat", "reply")},
        reranking=True,
    )
    with build_container(settings, embedder=embedder) as c:
        ask = c.ask_question()
        for q in asked:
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
            print("ANSWER " + json.dumps(row, ensure_ascii=False), flush=True)


def score_hops(
    home: Path, embedder: LocalEmbeddings, model: str, asked: Iterable[object], label: str = "hops"
) -> None:
    """Questions through the graph: how many of the answers the model names, and whether it
    names anyone (or anything) that is not an answer."""
    from scripts.eval.hops import HopQuestion, mentioned

    settings = replace(
        Settings.load(home),
        provider="ollama",
        models={task: model for task in ("extraction", "comments", "chat", "reply")},
        reranking=True,
    )
    with build_container(settings, embedder=embedder) as c:
        ask = c.ask_question()
        for q in asked:
            assert isinstance(q, HopQuestion)
            answer = ask.execute(q.text)
            named = sum(mentioned(a, answer.text) for a in q.answers)
            wrong = sum(mentioned(w, answer.text) for w in q.wrong)
            row = {
                "set": label,
                "kind": q.kind,
                "question": q.text,
                "named": named,
                "of": len(q.answers),
                "wrong": wrong,
                "outcome": "right" if named == len(q.answers) and not wrong else "not right",
                "answer": answer.text[:600],
            }
            print("ANSWER " + json.dumps(row, ensure_ascii=False), flush=True)


def show_plans(args: argparse.Namespace) -> int:
    """Ordinary questions (the benchmark's and the held-out sets') that the patterns leave
    alone but the first look sends to the model: each one the model plans as a question
    about people would get a list of names instead of an answer."""
    from postloom.application.use_cases.plan_question import may_ask_about_people, plan
    from postloom.domain.hops import hop_in
    from scripts.eval.library import plan as library_plan

    if args.shard.split("/")[0] != "1":
        return 0
    items = library_plan()
    for it in items:
        it.id = it.ref
    asked = [q.text for q in questions(items)]
    for path in (heldout.HELDOUT, heldout.SECOND, heldout.THIRD):
        asked += [q.text for q in heldout.load(items, path)]
    settings = replace(
        Settings.load(args.home),
        provider="ollama",
        models={task: args.model for task in ("extraction", "comments", "chat", "reply")},
    )
    with build_container(settings, embedder=LocalEmbeddings(args.models)) as c:
        chat = c.ask_question()._chat  # pyright: ignore[reportPrivateUsage]
        looked = taken = 0
        for text in asked:
            if hop_in(text) is not None or not may_ask_about_people(text):
                continue
            looked += 1
            hop = plan(chat, text)
            taken += hop is not None
            print("PLAN " + json.dumps({"question": text, "hop": str(hop)}), flush=True)
    print(f"PLANS {len(asked)} ordinary questions, {looked} sent to the model, {taken} taken")
    return 0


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
        "--hops", action="store_true", help="Ask the questions through the graph instead."
    )
    parser.add_argument(
        "--no-graph", action="store_true", help="Without the graph answers, as 0.5.0 answered."
    )
    parser.add_argument(
        "--as-0.6",
        dest="as_06",
        action="store_true",
        help="Without translation and the model's planning, as 0.6.0 answered.",
    )
    parser.add_argument(
        "--languages",
        action="store_true",
        help="Compare 0.6.0 and 0.7.0 on questions in German and Persian (first shard only).",
    )
    parser.add_argument(
        "--plans",
        action="store_true",
        help="Show which ordinary questions the model would plan as questions about people.",
    )
    args = parser.parse_args(argv)
    if args.plans:
        return show_plans(args)
    if args.languages:
        if args.shard.split("/")[0] != "1":
            return 0
        from scripts.eval.languages import compare

        print(compare(args.models, args.model, args.unseal, Path(".eval")))
        return 0

    embedder = LocalEmbeddings(args.models)
    items = build_library(args.home, embedder)
    musts = expected(items)
    i, n = (int(part) for part in args.shard.split("/"))
    from postloom.application.use_cases import ask_question

    if args.no_graph:
        ask_question.GRAPH_ANSWERS = False
    if args.as_06:
        ask_question.TRANSLATE_QUESTIONS = False
        ask_question.PLAN_QUESTIONS = False
    if args.hops:
        from scripts.eval.hops import (
            HELDOUT,
            LANG_HELDOUT,
            LANG_SEALED,
            SECOND,
            SECOND_SEALED,
            hop_questions,
            load_hops,
        )

        score_hops(args.home, embedder, args.model, hop_questions(items)[i - 1 :: n])
        held = [
            ("hops-heldout", HELDOUT),
            ("hops2-heldout", SECOND),
            ("lang-hops-heldout", LANG_HELDOUT),
        ]
        if args.unseal:
            held += [("hops2-sealed", SECOND_SEALED), ("lang-hops-sealed", LANG_SEALED)]
        for label, path in held:
            score_hops(args.home, embedder, args.model, load_hops(path)[i - 1 :: n], label)
        return 0
    asked = [q for q in questions(items) if not q.gold or q.text in musts]
    score(args.home, embedder, args.model, asked[i - 1 :: n], "benchmark", musts)
    sets = [
        ("heldout", heldout.HELDOUT),
        ("heldout-2", heldout.SECOND),
        ("heldout-3", heldout.THIRD),
    ]
    if args.unseal:
        sets.append(("sealed", heldout.SEALED))
    for label, path in sets:
        absent = [q for q in heldout.load(items, path) if not q.gold]
        score(args.home, embedder, args.model, absent[i - 1 :: n], label, musts)
    return 0


if __name__ == "__main__":
    sys.exit(main())
