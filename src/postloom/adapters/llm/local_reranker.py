"""A cross-encoder that re-scores search results on this computer, with fastembed.

Embeddings compare a question and a passage from two separate summaries; a cross-encoder
reads them together, which is slower but much better at telling a passage that answers
the question from one that only shares its subject. postloom uses it to decide whether
the library holds an answer at all (see AskQuestion), on the 30 best candidates.

The model (``Xenova/ms-marco-MiniLM-L-6-v2``, ~80 MB, English, Apache-2.0) is downloaded
once into ``<home>/models`` the first time a question is asked. Loading is lazy and
thread-safe.
"""

from __future__ import annotations

import importlib
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from postloom.application.errors import ProviderUnavailableError

ACCURATE_RERANKER = "BAAI/bge-reranker-v2-m3-int8"
"""The default: reads about a hundred languages and recognises a question asked in other
words far better than the light one (Apache-2.0, ~570 MB; 1-3 s per question on a laptop)."""
LIGHT_RERANKER = "Xenova/ms-marco-MiniLM-L-6-v2"
"""For slower computers: English only, ~80 MB, about half a second per question."""
DEFAULT_RERANKER = ACCURATE_RERANKER
MULTILINGUAL_RERANKER = ACCURATE_RERANKER

BARS: dict[str, dict[str, float]] = {
    ACCURATE_RERANKER: {"relaxed": -5.5, "balanced": -4.5, "strict": -3.5},
    LIGHT_RERANKER: {"relaxed": -7.0, "balanced": -6.0, "strict": -5.0},
}
"""The lowest best score that counts as an answer, per model and strictness. Chosen on the
retrieval benchmark's own questions (scripts/eval/models.py), never on held-out ones; see
docs/benchmark.md."""


class LocalReranker:
    def __init__(self, cache_dir: Path, model: str = DEFAULT_RERANKER) -> None:
        self._cache_dir = cache_dir
        self._model_name = model
        self._model: Any = None
        self._lock = threading.Lock()

    @property
    def name(self) -> str:
        return f"local:{self._model_name}"

    @property
    def reads(self) -> int:
        """How many candidates it reads per question: the accurate one is slower, so it
        reads the best 20 (measured: within 2-4 points of reading 40, at a third of the
        time); the light one reads 40."""
        return 20 if self._model_name == ACCURATE_RERANKER else 40

    def bar(self, strictness: str) -> float:
        return BARS.get(self._model_name, {}).get(strictness, float("-inf"))

    def scores(self, query: str, passages: Sequence[str]) -> list[float]:
        if not passages:
            return []
        model = self._load()
        with self._lock:
            return [float(s) for s in model.rerank(query, list(passages), batch_size=32)]

    def _load(self) -> Any:
        with self._lock:
            if self._model is None:
                try:
                    module = importlib.import_module("fastembed.rerank.cross_encoder")
                except ImportError as error:
                    raise ProviderUnavailableError(
                        "Reranking needs the fastembed package. Reinstall postloom."
                    ) from error
                self._cache_dir.mkdir(parents=True, exist_ok=True)
                try:
                    self._model = module.TextCrossEncoder(
                        model_name=self._model_name, cache_dir=str(self._cache_dir)
                    )
                except Exception as error:  # download or model errors, from many libraries
                    raise ProviderUnavailableError(
                        f"Couldn't load the reranking model {self._model_name}. The first "
                        "question downloads it (80-570 MB), which needs an internet "
                        f"connection. ({error})"
                    ) from error
            return self._model
