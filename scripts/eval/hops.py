"""Questions that need several steps through the graph, and how well postloom answers them.

    PYTHONPATH=. uv run python scripts/eval/hops.py --embedder local

"Who commented on my fine-tuning posts?" is not in any one passage: the answer comes from
finding the posts on a subject, then the people who commented on them. Each question here
is answered by following the benchmark library's own structure (scripts/eval/library.py),
so its answer is known exactly:

- commenters: subject -> its articles and posts -> the people who commented;
- companies: subject -> commenters -> the organisations in their headlines;
- subjects: person -> what they commented on -> its subjects;
- both: two subjects -> the people who commented on each -> those in both;
- most: subject -> commenters -> who wrote the most comments there.

Scored on the sources postloom would give the model (no model is called): an answer counts
as given when its name appears in them. "Given" can't see a wrong name, because comment
threads name everyone in them; scripts/eval/answers.py scores that, through a model.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import time
import tomllib
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

from postloom.bootstrap import build_container
from postloom.domain.graph import NodeId
from postloom.settings import Settings
from scripts.eval.corpus import OWNER, PEOPLE, THEMES, Theme
from scripts.eval.library import COMPANIES, Item, build_library
from scripts.eval.run import embedder_for
from tests.fakes import FakeChat

KINDS = {
    "commenters": "Who commented on a subject",
    "companies": "Where the commenters on a subject work",
    "subjects": "What a person comments on",
    "both": "Who commented on two subjects",
    "most": "Who comments most on a subject",
    "people": "People (held out)",
    "organisations": "Organisations (held out)",
    "none": "Nobody (held out)",
}
HELDOUT = Path(__file__).with_name("graph-heldout.toml")
"""Questions through the graph by a separate writer, from the library alone: never used to
choose a setting."""
SEALED = Path(__file__).with_name("graph-sealed.toml")
"""The same writer's second set: unsealed and scored once for 0.6.0; now an ordinary set."""
SECOND = Path(__file__).with_name("graph2-heldout.toml")
"""Questions about people asked in many different wordings, by a second separate writer
(0.7.0): checked during the work, never used to choose a setting."""
SECOND_SEALED = Path(__file__).with_name("graph2-sealed.toml")
"""That writer's second set: scored once, when the 0.7.0 work is final (--unseal)."""
LANG_HELDOUT = Path(__file__).with_name("lang-heldout.toml")
"""German and Persian questions by the same writer: those about people are scored here."""
LANG_SEALED = Path(__file__).with_name("lang-sealed.toml")


@dataclass(frozen=True)
class HopQuestion:
    kind: str
    text: str
    answers: tuple[frozenset[str], ...]
    """Each answer, as the spellings that count for it."""
    wrong: tuple[frozenset[str], ...] = ()
    """Names that would be a wrong answer: scored on the model's answer, not on sources."""


def _said(items: list[Item]) -> dict[str, Counter[str]]:
    """For each theme, how many comments each person wrote under its items."""
    out: dict[str, Counter[str]] = {t.key: Counter() for t in THEMES}
    for item in items:
        for m in item.comments:
            if m.author_name != OWNER:
                out[item.theme.key][m.author_name] += 1
    return out


def _company(name: str) -> str | None:
    headline = PEOPLE[name][0]
    return next((c for c in COMPANIES if c in headline), None)


SUBJECT_WORDS: dict[str, frozenset[str]] = {
    "caching": frozenset({"caching", "cache"}),
    "rag-eval": frozenset({"evaluating RAG", "RAG evaluation", "evaluation"}),
    "agents": frozenset({"agents", "agent"}),
    "vector-search": frozenset({"vector search", "hybrid retrieval", "hybrid search"}),
    "fine-tuning": frozenset({"fine-tuning", "fine-tune", "finetuning", "LoRA"}),
    "security": frozenset({"prompt injection", "security"}),
    "serving": frozenset({"GPU serving", "serving", "inference cost"}),
    "observability": frozenset({"monitoring", "observability"}),
    "vision": frozenset({"vision", "multimodal"}),
    "multilingual": frozenset({"multilingual", "tokenization", "tokenisation"}),
}
"""Words that name a subject in an answer, however it is phrased."""


def _subject(theme: Theme) -> frozenset[str]:
    return SUBJECT_WORDS[theme.key] | {theme.phrase}


def _person(name: str) -> frozenset[str]:
    """A person named in full or by surname (the corpus's surnames are all different)."""
    return frozenset({name, name.split()[-1]})


def _names(people: set[str]) -> tuple[frozenset[str], ...]:
    return tuple(_person(p) for p in sorted(people))


def mentioned(spellings: frozenset[str], text: str) -> bool:
    """Whether any spelling occurs in the text as whole words, ignoring case."""
    return any(re.search(rf"\b{re.escape(s)}\b", text, re.IGNORECASE) for s in spellings)


def hop_questions(items: list[Item]) -> list[HopQuestion]:
    said = _said(items)
    everyone = {p for c in said.values() for p in c}
    out: list[HopQuestion] = []
    ask_who = (
        "Who commented on my posts about {}?",
        "Which people have joined the discussion on {}?",
        "Who has left comments under what I wrote on {}?",
    )
    for n, theme in enumerate(THEMES):
        people = set(said[theme.key])
        out.append(
            HopQuestion(
                "commenters",
                ask_who[n % 3].format(theme.phrase),
                _names(people),
                _names(everyone - people),
            )
        )
    for theme in THEMES:
        companies = {c for p in said[theme.key] if (c := _company(p))}
        if companies:
            out.append(
                HopQuestion(
                    "companies",
                    f"Which companies do the people commenting on {theme.phrase} work at?",
                    tuple(frozenset({c}) for c in sorted(companies)),
                    tuple(frozenset({c}) for c in sorted(set(COMPANIES) - companies)),
                )
            )
    ask_subjects = (
        "Which of my subjects does {} comment on?",
        "What topics does {} usually discuss under my posts?",
        "On which subjects has {} commented?",
    )
    people = sorted(everyone)
    for n, person in enumerate(people[::2]):
        themes = [t for t in THEMES if said[t.key][person]]
        others = [t for t in THEMES if not said[t.key][person]]
        out.append(
            HopQuestion(
                "subjects",
                ask_subjects[n % 3].format(person),
                tuple(_subject(t) for t in themes),
                tuple(_subject(t) for t in others),
            )
        )
    pairs = [(a, b) for i, a in enumerate(THEMES) for b in THEMES[i + 1 :]]
    pairs = pairs[::3] + pairs[1::3] + pairs[2::3]  # spread over all subjects
    asked_both = 0
    for a, b in pairs:
        both = set(said[a.key]) & set(said[b.key])
        if not both or asked_both >= 10 or (a.key, b.key) in _SKIP_PAIRS:
            continue
        if len(both) > 4:
            continue  # a long list is a listing question, not a test of the intersection
        asked_both += 1
        either = set(said[a.key]) | set(said[b.key])
        out.append(
            HopQuestion(
                "both",
                f"Who commented on both {a.phrase} and {b.phrase}?",
                _names(both),
                _names(either - both),
            )
        )
    for theme in THEMES:
        ranked = said[theme.key].most_common()
        if len(ranked) > 1 and ranked[0][1] > ranked[1][1]:
            top = ranked[0][0]
            out.append(
                HopQuestion(
                    "most",
                    f"Who comments most on my {theme.phrase} posts?",
                    (_person(top),),
                    _names(set(said[theme.key]) - {top}),
                )
            )
    return out


_SKIP_PAIRS: frozenset[tuple[str, str]] = frozenset()


class HopHeldOutError(ValueError):
    pass


def load_hops(path: Path) -> list[HopQuestion]:
    """A held-out set of questions through the graph (see scripts/eval/HELDOUT.md). Errors
    name the question by number only, so a sealed set stays unread."""
    if not path.exists():
        return []
    raw = tomllib.loads(path.read_text("utf-8")).get("question", [])
    people = set(PEOPLE)
    out: list[HopQuestion] = []
    for n, entry in enumerate(raw, start=1):
        text = str(entry.get("text", "")).strip()
        kind = str(entry.get("kind", ""))
        answers = entry.get("answers", [])
        if "lang" in entry and kind not in ("people", "organisations", "subjects", "none"):
            continue  # an ordinary question in a language file: languages.py scores it
        if not text or kind not in ("people", "organisations", "subjects", "none"):
            raise HopHeldOutError(f"Question {n}: no text, or an unknown kind {kind!r}.")
        if kind == "subjects":
            right = tuple(frozenset(str(w) for w in a) for a in answers)
            wrong = tuple(frozenset(str(w) for w in a) for a in entry.get("wrong", []))
            out.append(HopQuestion("subjects", text, right, wrong))
            continue
        names = [str(a) for a in answers]
        if kind == "organisations":
            unknown = [a for a in names if not any(a in PEOPLE[p][0] for p in people)]
            if unknown:
                raise HopHeldOutError(f"Question {n}: no headline names {unknown}.")
            others = {c for c in COMPANIES if c not in names}
            out.append(HopQuestion(kind, text, tuple(frozenset({a}) for a in names), _orgs(others)))
            continue
        unknown = [a for a in names if a not in people]
        if unknown or (kind == "none") != (not names):
            raise HopHeldOutError(f"Question {n}: unknown people {unknown}, or a wrong kind.")
        kind = "most" if entry.get("ranked") else kind
        # Naming who the question asks about ("did Ravi...", "anyone from Quillbase") is no
        # wrong answer.
        asked = {
            p
            for p in people
            if mentioned(_person(p), text) or (_company(p) or "-").casefold() in text.casefold()
        }
        wrong = _names(people - set(names) - asked)
        out.append(HopQuestion(kind, text, _names(set(names)), wrong))
    return out


def _orgs(names: set[str]) -> tuple[frozenset[str], ...]:
    return tuple(frozenset({c}) for c in sorted(names))


@dataclass(frozen=True)
class HopResult:
    question: HopQuestion
    given: int
    """Answers whose name appears in the sources."""
    chars: int
    sources: int
    seconds: float = 0.0
    """Finding the sources, without the model's answer."""
    exact: bool | None = None
    """The list worked out from the graph names every answer and nothing wrong; None when
    no such list was given."""

    @property
    def recall(self) -> float:
        return self.given / len(self.question.answers) if self.question.answers else 1.0

    @property
    def complete(self) -> bool:
        return self.given == len(self.question.answers)


def measure_hops(
    home: Path, embedder: object, asked: list[HopQuestion], reranker: object | None
) -> list[HopResult]:
    settings = replace(Settings.load(home), reranking=reranker is not None)
    results: list[HopResult] = []
    with build_container(
        settings,
        embedder=embedder,  # type: ignore[arg-type]
        chat=FakeChat(),
        reranker=reranker,  # type: ignore[arg-type]
    ) as c:
        ask = c.ask_question()
        for q in asked:
            started = time.perf_counter()
            sources = ask.sources(q.text)
            seconds = time.perf_counter() - started
            text = "\n".join(f"{s.title}\n{s.section}\n{s.text}" for s in sources).casefold()
            given = sum(mentioned(a, text) for a in q.answers)
            card = "\n".join(s.text for s in sources if s.kind == "graph")
            if q.kind == "most":
                # A ranked list names everyone: right when the answer comes first.
                card = next((line for line in card.splitlines() if line.startswith("- ")), "")
            exact = (
                all(mentioned(a, card) for a in q.answers)
                and not any(mentioned(w, card) for w in q.wrong)
                if card
                else None
            )
            results.append(HopResult(q, given, len(text), len(sources), seconds, exact))
    return results


def subject_sets(home: Path, embedder: object, items: list[Item], reranker: object | None) -> str:
    """The first step on its own: how many of a subject's articles and posts it finds, and
    how many others it takes for them."""
    settings = replace(Settings.load(home), reranking=reranker is not None)
    lines = [
        "| Subject | Its items | Found | Others taken |",
        "|---|---:|---:|---:|",
    ]
    total = [0, 0, 0]
    with build_container(
        settings,
        embedder=embedder,  # type: ignore[arg-type]
        chat=FakeChat(),
        reranker=reranker,  # type: ignore[arg-type]
    ) as c:
        ask = c.ask_question()
        for theme in THEMES:
            gold = {it.id for it in items if it.theme is theme}
            got = {i.id for i in ask.items_about(theme.phrase, None)}
            row = (len(gold), len(gold & got), len(got - gold))
            total = [t + r for t, r in zip(total, row, strict=True)]
            lines.append(f"| {theme.phrase} | {row[0]} | {row[1]} | {row[2]} |")
            scores, bar = ask.subject_scores(theme.phrase, None)
            for it in items:
                score = scores.get(NodeId(it.id))
                mark = "ITS" if it.theme is theme else "OTHER"
                print(f"SCORE {theme.key} {mark} {score} bar={bar:.2f} {it.kind} {it.title[:60]}")
    lines.append(f"| **All** | {total[0]} | {total[1]} | {total[2]} |")
    return "\n".join(lines)


def hop_report(results: list[HopResult], label: str) -> str:
    lines = [
        f"# Questions through the graph ({label})",
        "",
        "| Questions | n | Answers in the sources | Complete | Exact list | Sources | Characters "
        "| Seconds |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for kind, name in KINDS.items():
        group = [r for r in results if r.question.kind == kind]
        if not group:
            continue
        recall = sum(r.recall for r in group) / len(group)
        complete = sum(r.complete for r in group) / len(group)
        sources = sum(r.sources for r in group) / len(group)
        chars = sum(r.chars for r in group) / len(group)
        exact = sum(bool(r.exact) for r in group) / len(group)
        seconds = statistics.median(r.seconds for r in group)
        lines.append(
            f"| {name} | {len(group)} | {recall:.0%} | {complete:.0%} | {exact:.0%} | "
            f"{sources:.1f} | {chars:,.0f} | {seconds:.1f} |"
        )
    recall = sum(r.recall for r in results) / len(results)
    complete = sum(r.complete for r in results) / len(results)
    lines += ["", f"All {len(results)}: {recall:.0%} of answers given, {complete:.0%} complete."]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure questions through the graph.")
    parser.add_argument("--embedder", default="fake")
    parser.add_argument("--home", type=Path, default=Path(".eval/home"))
    parser.add_argument("--models", type=Path, default=Path(".eval/models"))
    parser.add_argument("--list", action="store_true", help="Print the questions and stop.")
    parser.add_argument(
        "--unseal",
        action="store_true",
        help="Also score the sealed held-out set: only once a release's changes are final.",
    )
    args = parser.parse_args()
    embedder = embedder_for(args.embedder, args.models)
    items = build_library(args.home, embedder)
    asked = hop_questions(items)
    if args.list:
        for q in asked:
            print(json.dumps({"kind": q.kind, "q": q.text, "n": len(q.answers)}))
        return
    reranker = None
    if args.embedder == "local":
        from postloom.adapters.llm.local_reranker import LocalReranker

        reranker = LocalReranker(args.models)
    label = f"{embedder.name}, {'reranker' if reranker else 'cut-off'}"
    results = measure_hops(args.home, embedder, asked, reranker)
    print(hop_report(results, label))
    for name, path in [("held out", HELDOUT)] + ([("sealed", SEALED)] if args.unseal else []):
        held = load_hops(path)
        if held:
            print()
            print(hop_report(measure_hops(args.home, embedder, held, reranker), f"{label}, {name}"))
    print()
    print(subject_sets(args.home, embedder, items, reranker))
    for r in results:
        print(
            "HOP "
            + json.dumps(
                {
                    "kind": r.question.kind,
                    "q": r.question.text,
                    "given": r.given,
                    "of": len(r.question.answers),
                }
            )
        )


if __name__ == "__main__":
    main()
