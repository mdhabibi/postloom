"""The real local embedding model. Downloads it (~70 MB), so it only runs when asked:

RUN_LOCAL_MODEL_TESTS=1 uv run pytest tests/integration
"""

import os
from pathlib import Path

import pytest

from postloom.adapters.llm.local_embeddings import LocalEmbeddings, local_embeddings_installed
from postloom.application.ports.embeddings import DocumentText

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_LOCAL_MODEL_TESTS") != "1" or not local_embeddings_installed(),
    reason="set RUN_LOCAL_MODEL_TESTS=1 to download and test the local model",
)

CACHE = Path(os.environ.get("POSTLOOM_TEST_MODEL_CACHE", Path.home() / ".cache" / "postloom-test"))


def dot(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_local_vectors_are_unit_length_and_meaningful() -> None:
    model = LocalEmbeddings(CACHE)
    cache, leak, pasta = model.embed_documents(
        [
            DocumentText("Semantic caching", "Reuse an LLM answer when a new question is similar."),
            DocumentText("Data leakage", "Test information reaching training inflates scores."),
            DocumentText("Dinner", "Boil the pasta and stir in tomato sauce with basil."),
        ]
    )
    query = model.embed_query("when can I reuse a cached model answer?")
    assert len(query) == 768
    assert abs(dot(query, query) - 1.0) < 1e-4
    assert dot(query, cache) > dot(query, leak) > dot(query, pasta)
    assert model.name == "local:snowflake/snowflake-arctic-embed-m"


def test_local_reranker_tells_an_answer_from_other_passages() -> None:
    from postloom.adapters.llm.local_reranker import LocalReranker

    reranker = LocalReranker(CACHE)
    answer, other, pasta = reranker.scores(
        "What cosine similarity threshold do we use for cache hits?",
        [
            "For cache hits we use a cosine similarity threshold of 0.86.",
            "We fine-tuned the model on three thousand support tickets.",
            "Boil the pasta and stir in tomato sauce with basil.",
        ],
    )
    assert answer > max(other, pasta)
    assert answer >= reranker.bar("balanced")
