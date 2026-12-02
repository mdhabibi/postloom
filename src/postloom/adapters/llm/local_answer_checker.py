"""Does this passage answer the question? An extractive QA model that can say "no".

The reranker judges whether a passage is about a question. A question-answering model
trained on SQuAD 2.0, where a third of the questions have no answer in their passage,
judges something else: whether a span of the passage answers it. Its margin (best span
score minus the "no answer" score) is positive when it finds one.

The model is deepset's tinyroberta-squad2 (CC-BY-4.0, English, 82M parameters), as an
8-bit ONNX file (~82 MB) from a pinned revision of a community conversion; the file is
checked against its SHA-256 before it is loaded. Downloaded once into <home>/models.
"""

from __future__ import annotations

import hashlib
import importlib
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from postloom.application.errors import ProviderUnavailableError

REPOSITORY = "tomasmcm/deepset-tinyroberta-squad2-onnx"
REVISION = "5e283d30ff6f8e4c7bd71ee23eb7330b1d48ec76"
MODEL_FILE = "onnx/model_quantized.onnx"
MODEL_SHA256: str | None = None
"""Pinned once known; None only while the checker is being measured."""
MAX_TOKENS = 384
MAX_ANSWER_TOKENS = 30


class LocalAnswerChecker:
    def __init__(self, cache_dir: Path) -> None:
        self._cache_dir = cache_dir
        self._session: Any = None
        self._tokenizer: Any = None
        self._lock = threading.Lock()
        self.sha256: str | None = None

    @property
    def name(self) -> str:
        return "local:deepset/tinyroberta-squad2"

    def margins(self, question: str, passages: Sequence[str]) -> list[float]:
        """For each passage, the best answer span's score minus the no-answer score."""
        if not passages:
            return []
        session, tokenizer = self._load()
        np = importlib.import_module("numpy")
        out: list[float] = []
        with self._lock:
            for passage in passages:
                encoding = tokenizer.encode(question, passage)
                ids = encoding.ids[:MAX_TOKENS]
                sequence = encoding.sequence_ids[:MAX_TOKENS]
                feed = {
                    "input_ids": np.array([ids], dtype=np.int64),
                    "attention_mask": np.ones((1, len(ids)), dtype=np.int64),
                }
                start, end = session.run(None, feed)
                out.append(_margin(start[0].tolist(), end[0].tolist(), sequence))
        return out

    def _load(self) -> tuple[Any, Any]:
        with self._lock:
            if self._session is None:
                try:
                    hub = importlib.import_module("huggingface_hub")
                    runtime = importlib.import_module("onnxruntime")
                    tokenizers = importlib.import_module("tokenizers")
                except ImportError as error:
                    raise ProviderUnavailableError(
                        "The answer check needs onnxruntime and tokenizers. Reinstall postloom."
                    ) from error
                try:
                    folder = self._cache_dir / "answer-checker"
                    model = hub.hf_hub_download(
                        REPOSITORY, MODEL_FILE, revision=REVISION, cache_dir=str(folder)
                    )
                    vocab = hub.hf_hub_download(
                        REPOSITORY, "tokenizer.json", revision=REVISION, cache_dir=str(folder)
                    )
                except Exception as error:  # network and hub errors, from several libraries
                    raise ProviderUnavailableError(
                        "Couldn't download the answer-check model (~82 MB). The first "
                        f"question needs an internet connection. ({error})"
                    ) from error
                self.sha256 = _sha256(Path(model))
                if MODEL_SHA256 is not None and self.sha256 != MODEL_SHA256:
                    raise ProviderUnavailableError(
                        "The answer-check model file isn't the expected one; delete "
                        f"{folder} and try again."
                    )
                tokenizer = tokenizers.Tokenizer.from_file(vocab)
                tokenizer.enable_truncation(MAX_TOKENS, strategy="only_second")
                self._tokenizer = tokenizer
                self._session = runtime.InferenceSession(model, providers=["CPUExecutionProvider"])
            return self._session, self._tokenizer


def _margin(start: list[float], end: list[float], sequence: list[int | None]) -> float:
    """Best span inside the passage minus the score of the first token (no answer)."""
    context = [i for i, s in enumerate(sequence) if s == 1]
    if not context:
        return float("-inf")
    null = start[0] + end[0]
    best = float("-inf")
    top_starts = sorted(context, key=lambda i: start[i], reverse=True)[:20]
    allowed = set(context)
    for i in top_starts:
        for j in range(i, min(i + MAX_ANSWER_TOKENS, len(end))):
            if j in allowed:
                best = max(best, start[i] + end[j])
    return best - null


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()
