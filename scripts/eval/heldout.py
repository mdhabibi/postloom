"""The held-out questions: written by people who never saw the benchmark's own questions.

Settings are tuned on the 144 questions of library.py, so their scores fit that wording.
These questions are never used for tuning: they only check whether the numbers hold on
questions asked another way. Writers work from the library as a reader sees it
(``export.py``) and name answers by reference (A01, P17); see HELDOUT.md.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterable
from pathlib import Path

from scripts.eval.library import Item, Question

HELDOUT = Path(__file__).with_name("heldout.toml")
SECOND = Path(__file__).with_name("heldout-2.toml")
"""The second held-out set, unsealed and scored once for 0.4.0; now an ordinary test set."""
THIRD = Path(__file__).with_name("heldout-3.toml")
"""The third held-out set, unsealed and scored once for 0.5.0's models; now an ordinary test set."""
SEALED = Path(__file__).with_name("heldout-4.toml")
"""The fourth held-out set, scored only when the 0.5.0 work is final (--unseal)."""
KINDS = ("fact", "comment", "when", "broad", "absent")
_WORD = re.compile(r"[a-z0-9]+")
_STOP_WORDS = """a an and are about any did do does for from have how i in is it my of on
or the to was we what when which who why with you your"""
_STOP = frozenset(_STOP_WORDS.split())


class HeldOutError(ValueError):
    pass


def load(items: Iterable[Item], path: Path = HELDOUT) -> list[Question]:
    """The held-out questions, with their answers as item ids."""
    if not path.exists():
        return []
    by_ref = {item.ref: item for item in items}
    raw = tomllib.loads(path.read_text("utf-8")).get("question", [])
    out: list[Question] = []
    seen: set[str] = set()
    for n, entry in enumerate(raw, start=1):
        text = str(entry.get("text", "")).strip()
        answers = [str(a).strip().upper() for a in entry.get("answers", [])]
        if not text:
            raise HeldOutError(f"Question {n} has no text.")
        if text.casefold() in seen:
            raise HeldOutError(f"Question {n} repeats an earlier one: {text}")
        seen.add(text.casefold())
        unknown = [a for a in answers if a not in by_ref]
        if unknown:
            raise HeldOutError(f"Question {n} names unknown items {unknown}: {text}")
        kind = str(entry.get("kind") or _kind(answers))
        if kind not in KINDS or (kind == "absent") != (not answers):
            raise HeldOutError(f"Question {n} has kind {kind!r} with {len(answers)} answers.")
        out.append(Question(kind, text, frozenset(by_ref[a].id or a for a in answers)))
    return out


def _kind(answers: list[str]) -> str:
    return "absent" if not answers else "fact" if len(answers) == 1 else "broad"


def overlap(a: str, b: str) -> float:
    """Shared content words over the longer question's: near 1 means one copies the other."""
    wa, wb = _words(a), _words(b)
    return len(wa & wb) / max(len(wa), len(wb)) if wa and wb else 0.0


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.casefold()) if w not in _STOP}
