"""The local web app: a JSON API plus a static single-page frontend.

Security model (the server only ever listens on 127.0.0.1):
- **DNS rebinding**: requests whose Host header isn't localhost are refused, so a website
  that points its own domain at 127.0.0.1 can't talk to postloom.
- **CSRF**: every state-changing request must carry ``X-Postloom: 1``. Browsers won't let
  another site add a custom header to a cross-origin request without a CORS preflight,
  and postloom answers no preflights, so other sites can't trigger ingests (which cost
  API credits) or change settings.
- The API key is never sent back to the browser; the status endpoint only says whether
  one is configured and where it came from.

Handlers are plain functions: Starlette runs them in a thread pool, so slow model calls
don't block other requests. Each request borrows the wired container for its whole
duration, so saving settings (which rewires the app) never closes a database under a
request that is still running.

The vault can be edited outside postloom while the app is open. Before any request that
writes, edited notes are read first, so the app never overwrites an edit it hasn't seen.
"""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import subprocess
import tempfile
import threading
from collections.abc import AsyncGenerator, Awaitable, Callable, Generator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from pydantic import BaseModel, ValidationError
from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from postloom import __version__, how_to_run
from postloom.about import about
from postloom.adapters.llm.base import LlmBackend
from postloom.adapters.llm.local_embeddings import DEFAULT_LOCAL_MODEL, MULTILINGUAL_LOCAL_MODEL
from postloom.adapters.llm.providers import PROVIDERS, ProviderSpec, build_backend, provider_spec
from postloom.application.errors import (
    ApplicationError,
    BudgetExceededError,
    MediaTooLargeError,
    NotConfiguredError,
    ProviderAuthError,
    ProviderError,
)
from postloom.application.ports.chat import ChatMessage, Role
from postloom.application.ports.graph_export import ExportOptions
from postloom.application.use_cases import (
    UNSET,
    Decision,
    IngestArticleCommand,
    IngestPostCommand,
    SyncReport,
)
from postloom.application.use_cases.mentions import Accepted, mentions_of
from postloom.application.use_cases.relations import get_item
from postloom.bootstrap import Container, Settings
from postloom.config import read_config
from postloom.domain.errors import DomainError
from postloom.domain.graph import NodeId
from postloom.domain.media import media_type
from postloom.domain.text import canonical_url, web_url
from postloom.interfaces.desktop import ollama
from postloom.interfaces.web import schemas
from postloom.interfaces.web.import_job import ImportJob
from postloom.settings import MODEL_TASKS, save_settings

log = logging.getLogger("postloom.web")
MAX_BODY_BYTES = 2_000_000
"""Far above the largest article; stops a runaway request from filling memory."""

STATIC_DIR = Path(__file__).parent / "static"
mimetypes.add_type("font/woff2", ".woff2")  # missing from some platforms' tables
CSRF_HEADER = "x-postloom"
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]"})
# Everything is served by postloom itself; no inline scripts, nothing from the internet.
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'"
)

SettingsLoader = Callable[[], Settings]
ContainerFactory = Callable[[Settings], Container]


@dataclass
class _Wiring:
    """One wired container and how many running requests are using it."""

    container: Container
    settings: Settings
    users: int = 0
    retired: bool = False
    """Replaced by newer settings: close it once the last request using it finishes."""


class AppState:
    """Holds the wired container and rebuilds it when settings change."""

    def __init__(self, load_settings: SettingsLoader, make_container: ContainerFactory) -> None:
        self._load_settings = load_settings
        self._make_container = make_container
        self._lock = threading.RLock()
        self._sync_lock = threading.Lock()
        self._wiring: _Wiring | None = None
        self._borrowed = threading.local()
        self._report: SyncReport | None = None

    @property
    def settings(self) -> Settings:
        return self._wired().settings

    @property
    def container(self) -> Container:
        return self._wired().container

    @property
    def vault_report(self) -> SyncReport | None:
        """What the last sync with the vault did, if there was one."""
        self._wired()
        return self._report

    @contextmanager
    def request(self) -> Generator[None, None, None]:
        """Borrow the current wiring for one request, on the thread that handles it."""
        with self._lock:
            wiring = self._current()
            wiring.users += 1
        self._borrowed.wiring = wiring
        try:
            yield
        finally:
            self._release(self._borrowed.wiring)
            self._borrowed.wiring = None

    def reload(self) -> None:
        """Rewire with fresh settings. Requests still running keep the wiring they have."""
        with self._lock:
            old, self._wiring = self._wiring, None
            if old is not None:
                old.retired = True
                if old.users == 0:
                    old.container.close()
            mine: _Wiring | None = getattr(self._borrowed, "wiring", None)
            if mine is not None and mine is old:
                # The request that changed the settings sees their effect straight away.
                self._release(mine)
                fresh = self._current()
                fresh.users += 1
                self._borrowed.wiring = fresh

    def sync_if_changed(self) -> SyncReport | None:
        """Read notes that were edited outside postloom, if any were."""
        with self._sync_lock:
            container = self.container
            if not container.vault.changes():
                return None
            self._report = container.sync_vault().execute()
            return self._report

    def sync(self) -> SyncReport:
        with self._sync_lock:
            self._report = self.container.sync_vault().execute()
            return self._report

    def close(self) -> None:
        with self._lock:
            if self._wiring is not None:
                self._wiring.container.close()
                self._wiring = None

    def _wired(self) -> _Wiring:
        mine: _Wiring | None = getattr(self._borrowed, "wiring", None)
        if mine is not None:
            return mine
        with self._lock:
            return self._current()

    def _current(self) -> _Wiring:
        if self._wiring is None:
            settings = self._load_settings()
            container = self._make_container(settings)
            self._wiring = _Wiring(container, settings)
            if container.vault_report is not None:
                self._report = container.vault_report
        return self._wiring

    def _release(self, wiring: _Wiring) -> None:
        with self._lock:
            wiring.users -= 1
            if wiring.retired and wiring.users == 0:
                wiring.container.close()


BackendFactory = Callable[..., LlmBackend]


QUIT_DELAY_SECONDS = 0.3


def create_app(
    load_settings: SettingsLoader,
    make_container: ContainerFactory,
    *,
    connect: BackendFactory = build_backend,
    shutdown: Callable[[], None] | None = None,
) -> Starlette:
    """``connect`` builds a backend for "Test connection"; tests pass a fake one."""
    state = AppState(load_settings, make_container)

    def ping(request: Request) -> Response:
        """Tells a second `postloom start` that this one already serves the data folder."""
        return JSONResponse({"app": "postloom", "home": str(state.settings.home)})

    def quit_app(request: Request) -> Response:
        if shutdown is None:
            return JSONResponse({"error": "postloom can't be stopped from here."}, 400)
        # Stop a moment after the answer is sent, so the page can say that postloom stopped
        # (on Windows, stopping at once aborted the connection before the answer arrived).
        timer = threading.Timer(QUIT_DELAY_SECONDS, shutdown)
        return JSONResponse({"stopping": True}, background=BackgroundTask(timer.start))

    def about_page(request: Request) -> Response:
        info = about()
        return JSONResponse(
            {
                "name": info.name,
                "version": info.version,
                "description": info.description,
                "author": info.author,
                "license": info.license,
                "license_summary": info.license_summary,
                "license_text": info.license_text,
                "source": info.source,
                "website": info.website,
                "issues": info.issues,
                "changelog": info.changelog,
                "credits": [
                    {"name": c.name, "what": c.what, "license": c.license, "url": c.url}
                    for c in info.credits
                ],
            }
        )

    def status(request: Request) -> Response:
        container, settings = state.container, state.settings
        spec = settings.spec
        index_spaces = container.search_index.vector_spaces()
        articles = len(container.repository.list_articles())
        space = container.embedder.name if container.embedder else ""
        spent = container.usage().execute().cost_usd if container.usage_ledger else 0.0
        return JSONResponse(
            {
                "version": __version__,
                "home": str(settings.home),
                "vault": str(settings.vault_dir),
                "owner_name": settings.owner_name,
                "strictness": settings.strictness,
                "light_reranker": settings.light_reranker,
                "provider": None
                if spec is None
                else {
                    "id": spec.id,
                    "label": spec.label,
                    "configured": settings.configured,
                    "key": settings.api_key_source,
                    "base_url": settings.base_url,
                    "local": spec.local,
                },
                "providers": [schemas.provider_spec(p) for p in PROVIDERS.values()],
                "models": {task: settings.model(task) for task in MODEL_TASKS},
                "embeddings": {
                    "mode": settings.embeddings,
                    "space": space,
                    "local_model": settings.local_embedding_model,
                    "local_models": {
                        "english": DEFAULT_LOCAL_MODEL,
                        "multilingual": MULTILINGUAL_LOCAL_MODEL,
                    },
                    "available": container.embedder is not None,
                    "needs_reindex": bool(
                        container.embedder is not None and articles and not index_spaces.get(space)
                    ),
                },
                "budget": {"monthly_usd": settings.monthly_budget_usd, "spent_usd": spent},
                "ollama_context": settings.ollama_context,
                "locked": sorted(settings.locked),
                "articles": articles,
                "library_version": container.library_version,
                "people": len(container.repository.list_people()),
                "topics": [t.name for t in container.repository.list_topics()],
                "vault_changes": container.vault.changes().count,
                "start_command": how_to_run("start"),
                "can_quit": shutdown is not None,
                "vault_sync": schemas.sync_report(state.vault_report),
                "features": {
                    "ingest": container.extractor is not None,
                    "semantic_search": container.embedder is not None,
                    "chat": container.chat is not None,
                    "comments": container.thread_parser is not None,
                    "reply_drafts": (container.reply_chat or container.chat) is not None,
                    "describe_images": container.image_describer is not None,
                },
            }
        )

    def update_settings(request: Request, body: schemas.SettingsUpdate) -> Response:
        changes = {name: getattr(body, name) for name in body.model_fields_set}
        try:
            save_settings(state.settings.home, **changes)
        except ValueError as error:
            raise ApplicationError(str(error)) from error
        state.reload()
        return status(request)

    def test_connection(request: Request, body: schemas.ConnectionTest) -> Response:
        current = state.settings
        spec = provider_spec(body.provider)
        same = current.provider == spec.id
        saved_url = (current.base_url if same else _saved_url(current, spec)) or spec.base_url
        url = body.base_url or saved_url
        key = body.api_key
        if not key and _same_address(url, saved_url):
            # A saved key is only ever sent to the address it was saved for.
            key = current.api_key if same else _other_key(current, spec)
        if not key and spec.needs_key:
            hint = (
                "Enter the API key to test a different server address."
                if not _same_address(url, saved_url)
                else f"Enter your {spec.label} API key first."
            )
            return JSONResponse({"ok": False, "message": hint, "models": []})
        try:
            backend = connect(
                spec.id, api_key=key, base_url=url, ollama_context=current.ollama_context
            )
            models = backend.list_models()
        except (ProviderError, NotConfiguredError) as error:
            return JSONResponse({"ok": False, "message": str(error), "models": []})
        label = "model" if len(models) == 1 else "models"
        message = (
            f"Connected to {spec.label}: {len(models)} {label} available."
            if models
            else f"Connected to {spec.label}."
        )
        if spec.local and not models:
            message = f"{spec.label} is running but has no models yet. Run `ollama pull <model>`."
        return JSONResponse({"ok": True, "message": message, "models": models})

    downloads = ollama.Downloads()

    def ollama_url(given: str | None) -> str:
        spec = provider_spec("ollama")
        current = state.settings
        saved = current.base_url if current.provider == "ollama" else _saved_url(current, spec)
        url = (given or saved or spec.base_url or "").strip()
        if not url.lower().startswith(("http://", "https://")):
            raise ApplicationError("The Ollama address must start with http:// or https://.")
        return url

    def ollama_status(request: Request) -> Response:
        url = ollama_url(request.query_params.get("url"))
        models = ollama.running_models(url)
        memory = ollama.memory_gb()
        best = ollama.recommended(memory)
        download = downloads.current
        return JSONResponse(
            {
                "url": url,
                "installed": models is not None or ollama.installed(),
                "running": models is not None,
                "models": models or [],
                "memory_gb": None if memory is None else round(memory),
                "download_page": ollama.DOWNLOAD_PAGE,
                "suggestions": [
                    {
                        "name": s.name,
                        "size_gb": s.size_gb,
                        "label": s.label,
                        "why": s.why,
                        "recommended": s.name == best,
                        "installed": any(
                            m == s.name or m == s.name + ":latest" for m in models or []
                        ),
                    }
                    for s in ollama.SUGGESTIONS
                ],
                "download": None
                if download is None
                else {
                    "model": download.model,
                    "status": download.status,
                    "completed": download.completed,
                    "total": download.total,
                    "done": download.done,
                    "error": download.error,
                },
            }
        )

    def ollama_start(request: Request, body: schemas.OllamaStart) -> Response:
        try:
            ollama.start()
        except (OSError, subprocess.SubprocessError) as error:
            raise ApplicationError(f"Couldn't start Ollama: {error}") from error
        return JSONResponse({"starting": True})

    def ollama_pull(request: Request, body: schemas.OllamaPull) -> Response:
        try:
            started = downloads.start(ollama_url(body.base_url), body.model.strip())
        except ValueError as error:
            raise ApplicationError(str(error)) from error
        return JSONResponse({"model": started.model}, status_code=202)

    def usage(request: Request) -> Response:
        month = request.query_params.get("month") or None
        return JSONResponse(schemas.usage_summary(state.container.usage().execute(month)))

    def reindex(request: Request) -> Response:
        container = state.container
        result = container.reindex_all().execute()
        links = container.suggest_links().execute()
        return JSONResponse(
            {
                "articles": result.articles,
                "chunks": result.chunks,
                "embedded": result.embedded,
                "reused": result.reused,
                "suggested_links": links.added,
            }
        )

    def list_articles(request: Request) -> Response:
        articles = state.container.browse().list_articles()
        return JSONResponse({"articles": [schemas.article_summary(a) for a in articles]})

    def get_article(request: Request) -> Response:
        article_id = request.query_params.get("id", "")
        detail = state.container.browse().get_article(NodeId(article_id))
        if detail is None:
            return _error(404, "Article not found.")
        return JSONResponse(schemas.article_detail(detail))

    def ingest(request: Request, body: schemas.IngestRequest) -> Response:
        container = state.container
        command = IngestArticleCommand(
            article_text=body.article_text,
            post_text=body.post_text,
            article_url=body.article_url or None,
            post_url=body.post_url or None,
            published_on=body.published_on,
        )
        result = container.ingest_article().execute(command)
        suggested = 0
        try:
            indexed = container.index_article().execute(result.article.id)
            index_error = None
        except (ProviderError, BudgetExceededError) as error:
            indexed, index_error = None, str(error)
        else:
            suggested = container.suggest_links().execute().added
        view = schemas.ingest_result(result, indexed, index_error, suggested)
        return JSONResponse(view, status_code=201)

    def ingest_post(request: Request, body: schemas.PostIngestRequest) -> Response:
        container = state.container
        command = IngestPostCommand(
            text=body.text, url=body.url or None, published_on=body.published_on
        )
        result = container.ingest_post().execute(command)
        try:
            indexed = container.index_article().execute(result.post.id)
            index_error = None
        except (ProviderError, BudgetExceededError) as error:
            indexed, index_error = None, str(error)
        view = schemas.post_ingest_result(result, indexed, index_error)
        return JSONResponse(view, status_code=201)

    def update_post(request: Request, body: schemas.PostUpdate) -> Response:
        sent = body.model_fields_set
        container = state.container
        post = container.update_post().execute(
            NodeId(body.id),
            topics=body.topics,
            url=body.url if "url" in sent else UNSET,
            published_on=body.published_on if "published_on" in sent else UNSET,
        )
        detail = container.browse().get_article(post.id)
        assert detail is not None
        return JSONResponse(schemas.article_detail(detail))

    def delete_post(request: Request) -> Response:
        post = state.container.delete_post().execute(NodeId(_id(request)))
        return JSONResponse({"deleted": post.id, "title": post.title})

    def mentions_get(request: Request) -> Response:
        container = state.container
        item = NodeId(_id(request))
        if get_item(container.repository, item) is None:
            raise ApplicationError(f"Unknown article or post: {item}")
        confirmed = [
            {
                "target": edge.target,
                "name": name,
                "category": category,
                "evidence": edge.provenance.evidence,
            }
            for edge, name, category in mentions_of(container.repository, item)
        ]
        return JSONResponse(
            {
                "mentions": confirmed,
                "review": schemas.review(container.reviews.get(item)),
                "can_find": container.mention_finder is not None,
            }
        )

    def mentions_find(request: Request, body: schemas.MentionsFind) -> Response:
        owner = state.settings.owner_name or None
        found = state.container.find_mentions().execute(NodeId(body.id), owner)
        return JSONResponse(schemas.review(found))

    def mentions_confirm(request: Request, body: schemas.MentionsConfirm) -> Response:
        accepted = [
            Accepted(
                name=c.name,
                category=c.category,
                evidence=c.evidence,
                url=web_url(c.url) if c.url else None,
                match=NodeId(c.match) if c.match else None,
                found_as=c.found_as,
            )
            for c in body.accept
        ]
        done = state.container.confirm_mentions().execute(
            NodeId(body.id), accepted, body.dismiss, body.topics
        )
        return JSONResponse(
            {
                "added": list(done.added),
                "topics": list(done.topics),
                "review": schemas.review(done.review),
            }
        )

    def mention_remove(request: Request) -> Response:
        item = request.query_params.get("item", "")
        target = request.query_params.get("target", "")
        if not item or not target:
            raise ApplicationError("Missing item or target.")
        state.container.entities().remove_mention(NodeId(item), NodeId(target))
        return JSONResponse({"removed": target})

    # -- LinkedIn data export -----------------------------------------------------------
    importing = ImportJob()

    async def import_export(request: Request) -> Response:
        """The .zip is the request body; it's read into a temporary file, checked, and
        imported in the background. GET /api/import/linkedin follows the progress."""
        if _content_length(request) > MAX_UPLOAD_BYTES:
            return _error(413, UPLOAD_TOO_LARGE)
        handle, spooled = tempfile.mkstemp(prefix="postloom-export-", suffix=".zip")
        path = Path(spooled)
        try:
            size = 0
            with os.fdopen(handle, "wb") as out:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_UPLOAD_BYTES:
                        path.unlink(missing_ok=True)
                        return _error(413, UPLOAD_TOO_LARGE)
                    out.write(chunk)

            def begin() -> Response:
                with state.request():
                    state.sync_if_changed()
                    preview = state.container.import_linkedin_export().preview(path)
                importing.start(
                    path,
                    state.request,
                    lambda: state.container.import_linkedin_export(),
                )
                return JSONResponse(
                    {
                        "posts": preview.posts,
                        "articles": preview.articles,
                        "reposts_without_text": preview.reposts_without_text,
                        "drafts": preview.drafts,
                        "articles_need_a_model": preview.articles_need_a_model,
                        **importing.status(),
                    },
                    status_code=202,
                )

            response = await _guarded(request, begin)
            if response.status_code != 202:
                path.unlink(missing_ok=True)
            return response
        except BaseException:
            path.unlink(missing_ok=True)
            raise

    def import_status(request: Request) -> Response:
        return JSONResponse(importing.status())

    # -- images and videos -------------------------------------------------------------
    async def media_upload(request: Request) -> Response:
        """The file is the request body, so a large video never sits in memory: it goes to
        a temporary file, then into the vault."""
        params = request.query_params
        item, name = params.get("id", ""), params.get("name", "")
        caption, video = params.get("caption", ""), params.get("video", "")
        if not item or not name:
            return _error(400, "Missing id or name.")
        if _content_length(request) > MAX_UPLOAD_BYTES:
            return _error(413, UPLOAD_TOO_LARGE)
        handle, spooled = tempfile.mkstemp(prefix="postloom-upload-")
        try:
            size = 0
            with os.fdopen(handle, "wb") as out:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_UPLOAD_BYTES:
                        return _error(413, UPLOAD_TOO_LARGE)
                    out.write(chunk)

            def add() -> Response:
                with state.request():
                    state.sync_if_changed()
                    media = state.container.media()
                    data = _chunks_of(Path(spooled))
                    if video:
                        added = media.add_subtitles(NodeId(item), video, name, data)
                    else:
                        added = media.add(NodeId(item), name, data, caption)
                    return JSONResponse(schemas.media_view(added), status_code=201)

            return await _guarded(request, add)
        finally:
            Path(spooled).unlink(missing_ok=True)

    def media_update(request: Request, body: schemas.MediaCaption) -> Response:
        media = state.container.media().update(NodeId(body.id), body.file, body.caption)
        return JSONResponse(schemas.media_view(media))

    def media_describe(request: Request, body: schemas.MediaRef) -> Response:
        media = state.container.media().describe(NodeId(body.id), body.file)
        return JSONResponse(schemas.media_view(media))

    def media_remove(request: Request, body: schemas.MediaRef) -> Response:
        state.container.media().remove(NodeId(body.id), body.file)
        return JSONResponse({"removed": body.file})

    def media_move(request: Request, body: schemas.MediaMove) -> Response:
        moved = state.container.media().move(NodeId(body.id), body.file, body.position)
        return JSONResponse({"media": [schemas.media_view(m) for m in moved]})

    def media_file(request: Request) -> Response:
        with state.request():
            store = state.container.media_store
            try:
                path = store.locate(f"media/{request.path_params['path']}") if store else None
            except (ValueError, DomainError):
                path = None
        if path is None or not path.is_file():
            return _error(404, "No such image or video.")
        return FileResponse(path, media_type=media_type(path.name) or "application/octet-stream")

    def entities_list(request: Request) -> Response:
        manage = state.container.entities()
        return JSONResponse(
            {
                "entities": [schemas.entity(s.entity, s.count) for s in manage.summaries()],
                "pending": [
                    {**schemas.item_ref(p.item), "count": len(p.review.suggestions)}
                    for p in manage.pending()
                ],
            }
        )

    def entity_get(request: Request) -> Response:
        detail = state.container.entities().get(NodeId(_id(request)))
        return JSONResponse(schemas.entity_detail(detail))

    def entity_update(request: Request, body: schemas.EntityUpdate) -> Response:
        sent = body.model_fields_set
        manage = state.container.entities()
        manage.update(
            NodeId(body.id),
            name=body.name,
            category=body.category,
            url=body.url if "url" in sent else UNSET,
        )
        return JSONResponse(schemas.entity_detail(manage.get(NodeId(body.id))))

    def entity_merge(request: Request, body: schemas.EntityMerge) -> Response:
        merged = state.container.entities().merge(NodeId(body.id), NodeId(body.into))
        return JSONResponse(schemas.entity(merged))

    def entity_delete(request: Request) -> Response:
        gone = state.container.entities().delete(NodeId(_id(request)))
        return JSONResponse({"deleted": gone.id, "name": gone.name})

    def search(request: Request) -> Response:
        query = request.query_params.get("q", "")
        limit = min(max(int(request.query_params.get("limit", "10") or 10), 1), 50)
        found = state.container.search().execute(query, limit=limit)
        return JSONResponse(schemas.search_results(found))

    def ask(request: Request, body: schemas.AskRequest) -> Response:
        history = [ChatMessage(Role(m.role), m.text) for m in body.history]
        article = NodeId(body.article_id) if body.article_id else None
        person = NodeId(body.person_id) if body.person_id else None
        result = state.container.ask_question().execute(
            body.question, article_id=article, person_id=person, history=history
        )
        return JSONResponse(schemas.answer(result))

    def unanswered(request: Request) -> Response:
        limit = request.query_params.get("limit")
        found = state.container.unanswered()
        questions = found.list(int(limit) if limit and limit.isdigit() else None)
        return JSONResponse(schemas.unanswered(questions, remembering=found.remembering))

    def forget_unanswered(request: Request) -> Response:
        found = state.container.unanswered()
        if request.query_params.get("all") == "1":
            found.clear()
        else:
            found.forget(request.query_params.get("question", ""))
        return unanswered(request)

    def preview_comments(request: Request, body: schemas.CommentsPreviewRequest) -> Response:
        owner = state.settings.owner_name or None
        preview = state.container.preview_comments().execute(
            NodeId(body.article_id), body.text, owner
        )
        return JSONResponse(schemas.comments_preview(preview))

    def save_comments(request: Request, body: schemas.SaveCommentsRequest) -> Response:
        drafts = [m.to_draft() for m in body.messages]
        result = state.container.save_comments().execute(NodeId(body.article_id), drafts)
        return JSONResponse(schemas.comments_saved(result), status_code=201)

    def draft_reply(request: Request, body: schemas.ReplyDraftRequest) -> Response:
        draft = state.container.draft_reply().execute(
            NodeId(body.comment_id), guidance=body.guidance
        )
        return JSONResponse(schemas.reply_draft(draft))

    def overview(request: Request) -> Response:
        return JSONResponse(schemas.overview(state.container.overview().execute()))

    def graph(request: Request) -> Response:
        return JSONResponse(schemas.graph_data(state.container.graph().execute()))

    def export_formats(request: Request) -> Response:
        formats = state.container.export_graph().formats()
        return JSONResponse(
            {
                "formats": [
                    {"id": f.name, "title": f.title, "extension": f.extension} for f in formats
                ]
            }
        )

    def export_graph(request: Request) -> Response:
        params = request.query_params
        options = ExportOptions(
            text=params.get("text", "1") != "0", history=params.get("history", "0") == "1"
        )
        export = state.container.export_graph().execute(params.get("format", ""), options)
        return Response(
            export.content,
            media_type=export.media_type,
            headers={"Content-Disposition": f'attachment; filename="{export.filename}"'},
        )

    def review_link(request: Request, body: schemas.LinkReviewRequest) -> Response:
        link = state.container.review_link().execute(
            NodeId(body.article_id), NodeId(body.other_id), Decision(body.decision)
        )
        return JSONResponse(schemas.related_link(link))

    def suggest_links(request: Request) -> Response:
        result = state.container.suggest_links().execute()
        return JSONResponse(schemas.suggest_result(result))

    def list_people(request: Request) -> Response:
        people = state.container.people().list_people()
        return JSONResponse({"people": [schemas.person_summary(p) for p in people]})

    def get_person(request: Request) -> Response:
        person_id = request.query_params.get("id", "")
        detail = state.container.people().get_person(NodeId(person_id))
        if detail is None:
            return _error(404, "Person not found.")
        return JSONResponse(schemas.person_detail(detail))

    def update_person(request: Request, body: schemas.PersonUpdate) -> Response:
        new_id = state.container.update_person().execute(
            NodeId(body.id), profile_url=body.profile_url, notes=body.notes, tags=body.tags
        )
        return JSONResponse({"id": new_id})

    def update_article(request: Request, body: schemas.ArticleUpdate) -> Response:
        sent = body.model_fields_set
        container = state.container
        article = container.update_article().execute(
            NodeId(body.id),
            title=body.title,
            summary=body.summary,
            topics=body.topics,
            series=body.series if "series" in sent else UNSET,
            series_part=body.series_part if "series_part" in sent else UNSET,
            url=body.url if "url" in sent else UNSET,
            published_on=body.published_on if "published_on" in sent else UNSET,
        )
        detail = container.browse().get_article(article.id)
        assert detail is not None
        return JSONResponse(schemas.article_detail(detail))

    def delete_article(request: Request) -> Response:
        article = state.container.delete_article().execute(NodeId(_id(request)))
        return JSONResponse({"deleted": article.id, "title": article.title})

    def delete_person(request: Request) -> Response:
        deleted = state.container.delete_person().execute(NodeId(_id(request)))
        return JSONResponse({"name": deleted.name, "comments": deleted.comments})

    def list_topics(request: Request) -> Response:
        topics = state.container.topics().list()
        return JSONResponse({"topics": [schemas.topic_usage(t) for t in topics]})

    def add_topic(request: Request, body: schemas.TopicCreate) -> Response:
        state.container.topics().add(body.name, body.description)
        return list_topics(request)

    def update_topic(request: Request, body: schemas.TopicUpdate) -> Response:
        state.container.topics().update(
            NodeId(body.id), name=body.name, description=body.description
        )
        return list_topics(request)

    def delete_topic(request: Request) -> Response:
        state.container.topics().delete(NodeId(_id(request)))
        return list_topics(request)

    def vault(request: Request) -> Response:
        container = state.container
        changes = container.vault.changes()
        return JSONResponse(
            {
                "path": str(state.settings.vault_dir),
                "changed": [*changes.added, *changes.modified, *changes.removed],
                "last_sync": schemas.sync_report(state.vault_report),
            }
        )

    def sync_vault(request: Request) -> Response:
        return JSONResponse(schemas.sync_report(state.sync()))

    def index_page(request: Request) -> Response:
        return FileResponse(STATIC_DIR / "index.html")

    def api(
        handler: Callable[..., Response],
        body_model: type[BaseModel] | None = None,
        *,
        reads_vault: bool = True,
    ) -> Callable[[Request], Awaitable[Response]]:
        return _json(state, handler, body_model, reads_vault=reads_vault)

    routes = [
        Route("/", index_page),
        Route("/api/ping", ping),
        Route("/api/quit", api(quit_app, reads_vault=False), methods=["POST"]),
        Route("/api/status", api(status)),
        Route("/api/about", api(about_page)),
        Route(
            "/api/settings",
            api(update_settings, schemas.SettingsUpdate, reads_vault=False),
            methods=["PUT"],
        ),
        Route(
            "/api/settings/test",
            api(test_connection, schemas.ConnectionTest, reads_vault=False),
            methods=["POST"],
        ),
        Route("/api/usage", api(usage)),
        Route("/api/ollama", api(ollama_status, reads_vault=False)),
        Route(
            "/api/ollama/start",
            api(ollama_start, schemas.OllamaStart, reads_vault=False),
            methods=["POST"],
        ),
        Route(
            "/api/ollama/pull",
            api(ollama_pull, schemas.OllamaPull, reads_vault=False),
            methods=["POST"],
        ),
        Route("/api/reindex", api(reindex), methods=["POST"]),
        Route("/api/articles", api(list_articles)),
        Route("/api/articles", api(ingest, schemas.IngestRequest), methods=["POST"]),
        Route("/api/article", api(get_article)),
        Route("/api/article", api(update_article, schemas.ArticleUpdate), methods=["PUT"]),
        Route("/api/article", api(delete_article), methods=["DELETE"]),
        Route("/api/posts", api(ingest_post, schemas.PostIngestRequest), methods=["POST"]),
        Route("/api/post", api(update_post, schemas.PostUpdate), methods=["PUT"]),
        Route("/api/post", api(delete_post), methods=["DELETE"]),
        Route("/api/mentions", api(mentions_get)),
        Route("/api/mentions/find", api(mentions_find, schemas.MentionsFind), methods=["POST"]),
        Route(
            "/api/mentions/confirm",
            api(mentions_confirm, schemas.MentionsConfirm),
            methods=["POST"],
        ),
        Route("/api/mention", api(mention_remove), methods=["DELETE"]),
        Route("/api/entities", api(entities_list)),
        Route("/api/media/upload", media_upload, methods=["POST"]),
        Route("/api/import/linkedin", import_export, methods=["POST"]),
        Route("/api/import/linkedin", api(import_status)),
        Route("/api/media/update", api(media_update, schemas.MediaCaption), methods=["POST"]),
        Route("/api/media/describe", api(media_describe, schemas.MediaRef), methods=["POST"]),
        Route("/api/media/remove", api(media_remove, schemas.MediaRef), methods=["POST"]),
        Route("/api/media/move", api(media_move, schemas.MediaMove), methods=["POST"]),
        Route("/media/{path:path}", media_file),
        Route("/api/entity", api(entity_get)),
        Route("/api/entity", api(entity_update, schemas.EntityUpdate), methods=["PUT"]),
        Route("/api/entity", api(entity_delete), methods=["DELETE"]),
        Route("/api/entity/merge", api(entity_merge, schemas.EntityMerge), methods=["POST"]),
        Route("/api/search", api(search)),
        Route("/api/ask", api(ask, schemas.AskRequest), methods=["POST"]),
        Route("/api/unanswered", api(unanswered)),
        Route("/api/unanswered", api(forget_unanswered), methods=["DELETE"]),
        Route(
            "/api/comments/preview",
            api(preview_comments, schemas.CommentsPreviewRequest),
            methods=["POST"],
        ),
        Route("/api/comments", api(save_comments, schemas.SaveCommentsRequest), methods=["POST"]),
        Route("/api/reply-draft", api(draft_reply, schemas.ReplyDraftRequest), methods=["POST"]),
        Route("/api/overview", api(overview)),
        Route("/api/graph", api(graph)),
        Route("/api/export", api(export_graph)),
        Route("/api/export/formats", api(export_formats)),
        Route("/api/links", api(review_link, schemas.LinkReviewRequest), methods=["POST"]),
        Route("/api/links/suggest", api(suggest_links), methods=["POST"]),
        Route("/api/people", api(list_people)),
        Route("/api/person", api(get_person)),
        Route("/api/person", api(update_person, schemas.PersonUpdate), methods=["PUT"]),
        Route("/api/person", api(delete_person), methods=["DELETE"]),
        Route("/api/topics", api(list_topics)),
        Route("/api/topics", api(add_topic, schemas.TopicCreate), methods=["POST"]),
        Route("/api/topics", api(update_topic, schemas.TopicUpdate), methods=["PUT"]),
        Route("/api/topics", api(delete_topic), methods=["DELETE"]),
        Route("/api/vault", api(vault)),
        Route("/api/vault/sync", api(sync_vault, reads_vault=False), methods=["POST"]),
        Mount("/static", StaticFiles(directory=STATIC_DIR), name="static"),
    ]

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncGenerator[None, None]:
        yield
        state.close()

    app = Starlette(routes=routes, middleware=[Middleware(LocalOnlyMiddleware)], lifespan=lifespan)
    app.state.postloom = state
    return app


class LocalOnlyMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if _hostname(request.headers.get("host") or "") not in LOCAL_HOSTS:
            response: Response = _error(
                403, "postloom only accepts requests addressed to localhost."
            )
        elif request.method not in ("GET", "HEAD") and request.headers.get(CSRF_HEADER) != "1":
            response = _error(403, "Missing X-Postloom header.")
        else:
            response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = CSP
        return response


# -- plumbing -----------------------------------------------------------------------
def _hostname(host: str) -> str:
    """'localhost:8765' -> 'localhost', '[::1]:8765' -> '[::1]'."""
    host = host.strip().lower()
    if host.startswith("["):
        return host.split("]", 1)[0] + "]"
    return host.rsplit(":", 1)[0]


def _json(
    state: AppState,
    handler: Callable[..., Response],
    body_model: type[BaseModel] | None = None,
    *,
    reads_vault: bool = True,
) -> Callable[[Request], Awaitable[Response]]:
    """Wrap a sync handler: parse/validate the JSON body, run it in a thread, map errors.

    A request that writes first reads any notes edited outside postloom (``reads_vault``),
    so it works on what the vault says now.
    """

    def run(request: Request, args: list[Any]) -> Response:
        with state.request():
            if request.method in ("GET", "HEAD"):
                # A screen only reads: answer it from the library snapshot.
                with state.container.reading():
                    return handler(*args)
            if reads_vault:
                state.sync_if_changed()
            return handler(*args)

    async def endpoint(request: Request) -> Response:
        args: list[Any] = [request]
        if body_model is not None:
            if _content_length(request) > MAX_BODY_BYTES:
                return _error(413, TOO_LARGE)
            try:
                raw = await _read_json(request)
                args.append(body_model.model_validate(raw))
            except _TooLarge:
                return _error(413, TOO_LARGE)
            except ValidationError as error:
                return _error(422, _describe(error))
            except ValueError:
                return _error(400, "The request body must be JSON.")
        return await _guarded(request, lambda: run(request, args))

    return endpoint


async def _guarded(request: Request, work: Callable[[], Response]) -> Response:
    """Run ``work`` in a thread and turn what can go wrong into a message for the user."""
    try:
        return await run_in_threadpool(work)
    except MediaTooLargeError as error:
        return _error(413, str(error))
    except NotConfiguredError as error:
        return _error(409, str(error))
    except BudgetExceededError as error:
        return _error(402, str(error))
    except ProviderAuthError as error:
        return _error(401, str(error))
    except ProviderError as error:
        return _error(502, str(error))
    except (ApplicationError, DomainError, ValueError) as error:
        return _error(400, str(error))
    except Exception:
        # A bug, not something the user did. Say so plainly and keep the details in
        # the terminal, where they can be copied into a report.
        log.exception("Unexpected error in %s %s", request.method, request.url.path)
        return _error(
            500,
            "Something went wrong inside postloom. The terminal it runs in has the details.",
        )


TOO_LARGE = "That is too much text for one request."
MAX_UPLOAD_BYTES = 1_000_000_000
UPLOAD_TOO_LARGE = "That file is larger than 1 GB, the most postloom accepts."


def _chunks_of(path: Path, size: int = 1 << 20) -> Iterator[bytes]:
    with path.open("rb") as source:
        while chunk := source.read(size):
            yield chunk


class _TooLarge(Exception):
    pass


async def _read_json(request: Request) -> object:
    """The JSON body, read with a size limit even when no length was declared."""
    received = bytearray()
    async for chunk in request.stream():
        received += chunk
        if len(received) > MAX_BODY_BYTES:
            raise _TooLarge
    return json.loads(received or b"null")


def _id(request: Request) -> str:
    value = request.query_params.get("id", "")
    if not value:
        raise ApplicationError("Missing id.")
    return value


def _content_length(request: Request) -> int:
    try:
        return int(request.headers.get("content-length") or 0)
    except ValueError:
        return 0


def _same_address(first: str | None, second: str | None) -> bool:
    return canonical_url(first or "") == canonical_url(second or "")


def _saved_url(settings: Settings, spec: ProviderSpec) -> str | None:
    """The address saved for a provider other than the current one."""
    urls: object = read_config(settings.home).get("base_urls")
    value = cast(dict[str, object], urls).get(spec.id) if isinstance(urls, dict) else None
    return value if isinstance(value, str) and value else None


def _other_key(settings: Settings, spec: ProviderSpec) -> str | None:
    """The key for a provider other than the current one, to test a switch before saving."""
    for name in spec.key_envs:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    keys: object = read_config(settings.home).get("api_keys")
    value = cast(dict[str, object], keys).get(spec.id) if isinstance(keys, dict) else None
    return value if isinstance(value, str) and value else None


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def _describe(error: ValidationError) -> str:
    first = error.errors()[0]
    where = ".".join(str(part) for part in first["loc"]) or "body"
    return f"Invalid {where}: {first['msg']}"
