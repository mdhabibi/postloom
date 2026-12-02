"""Wiring decisions in the composition root."""

from pathlib import Path

import pytest

from postloom import bootstrap
from postloom.adapters.llm.embeddings import RemoteEmbeddings
from postloom.adapters.llm.local_embeddings import LocalEmbeddings
from postloom.bootstrap import build_container
from postloom.settings import Settings
from tests.fakes import FakeBackend


def embedder_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, installed: bool, **settings: object
) -> object:
    monkeypatch.setattr(bootstrap, "local_embeddings_installed", lambda: installed)
    config = Settings(home=tmp_path, api_key="k", **settings)  # type: ignore[arg-type]
    with build_container(config, backend=FakeBackend(provider=config.provider or "")) as c:
        return c.embedder


def test_local_embeddings_by_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    embedder = embedder_for(tmp_path, monkeypatch, installed=True, provider="anthropic")
    assert isinstance(embedder, LocalEmbeddings)


def test_without_local_embeddings_the_providers_are_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    embedder = embedder_for(tmp_path, monkeypatch, installed=False, provider="gemini")
    assert isinstance(embedder, RemoteEmbeddings)
    assert embedder.name == "gemini-embedding-2@768"


def test_without_local_or_provider_embeddings_search_uses_keywords(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert embedder_for(tmp_path, monkeypatch, installed=False, provider="anthropic") is None


def test_embeddings_can_be_turned_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    embedder = embedder_for(
        tmp_path, monkeypatch, installed=True, provider="gemini", embeddings="off"
    )
    assert embedder is None


def test_cutoffs_follow_the_embedder_in_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bootstrap, "local_embeddings_installed", lambda: False)
    settings = Settings(home=tmp_path, provider="gemini", api_key="k")  # configured for local
    with build_container(settings, backend=FakeBackend(provider="gemini")) as container:
        assert container.min_similarity == 0.66  # Gemini's calibration, not the local model's


def test_only_the_english_local_model_counts_as_english_only(tmp_path: Path) -> None:
    from dataclasses import replace

    from postloom.adapters.llm.local_embeddings import MULTILINGUAL_LOCAL_MODEL, LocalEmbeddings

    settings = Settings(home=tmp_path)
    english = build_container(settings, embedder=LocalEmbeddings(tmp_path))
    many = build_container(
        replace(settings, local_embedding_model=MULTILINGUAL_LOCAL_MODEL),
        embedder=LocalEmbeddings(tmp_path, MULTILINGUAL_LOCAL_MODEL),
    )
    try:
        assert english.english_only_search and not many.english_only_search
    finally:
        english.close()
        many.close()


def test_the_not_found_reranker_matches_the_search_language(tmp_path: Path) -> None:
    from dataclasses import replace

    from postloom.adapters.llm.local_embeddings import MULTILINGUAL_LOCAL_MODEL
    from postloom.adapters.llm.local_reranker import ACCURATE_RERANKER, LIGHT_RERANKER

    def reranker_for(settings: Settings) -> str | None:
        with build_container(settings) as c:
            return c.reranker.name if c.reranker else None

    english = Settings(home=tmp_path / "en", embeddings="local")
    many = replace(
        Settings(home=tmp_path / "many", embeddings="local"),
        local_embedding_model=MULTILINGUAL_LOCAL_MODEL,
    )
    assert reranker_for(english) == f"local:{ACCURATE_RERANKER}"
    assert reranker_for(replace(english, light_reranker=True)) == f"local:{LIGHT_RERANKER}"
    assert reranker_for(many) == f"local:{ACCURATE_RERANKER}"
    assert reranker_for(replace(many, light_reranker=True)) == f"local:{ACCURATE_RERANKER}"
    assert reranker_for(replace(many, reranking=False)) is None
