"""Import a LinkedIn data export: years of posts and articles in one go.

Each article and post goes through the same path as one pasted by hand (IngestArticle,
IngestPost), so recognising what's already in the library, topics and notes all work
the same; importing the same export twice changes nothing. Articles come first, each
with the post that announced it (the post that shared its link), so an announcement
never ends up as a separate post. Articles need a model to read them; without one,
they and their announcements are left out and reported, and posts are imported alone.

Comments other people wrote are not in LinkedIn's export: those are pasted, as before.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from postloom.application.errors import ApplicationError, BudgetExceededError, ProviderError
from postloom.application.ports.linkedin_export import (
    ExportedArticle,
    ExportedPost,
    ExportReader,
)
from postloom.application.use_cases.index_content import IndexArticle
from postloom.application.use_cases.ingest_article import IngestArticle, IngestArticleCommand
from postloom.application.use_cases.posts import IngestPost, IngestPostCommand
from postloom.domain.graph import NodeId
from postloom.domain.text import canonical_url


@dataclass(frozen=True, slots=True)
class ImportProgress:
    done: int
    total: int
    current: str
    """The title of the item being imported."""


@dataclass(slots=True)
class ImportReport:
    posts_added: int = 0
    posts_updated: int = 0
    articles_added: int = 0
    articles_updated: int = 0
    reposts_without_text: int = 0
    drafts: int = 0
    articles_need_a_model: int = 0
    not_indexed: int = 0
    skipped: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])
    """(title, why) for items that weren't imported."""
    notes: list[str] = field(default_factory=list[str])

    @property
    def imported(self) -> int:
        return self.posts_added + self.posts_updated + self.articles_added + self.articles_updated


@dataclass(frozen=True, slots=True)
class ExportPreview:
    posts: int
    articles: int
    reposts_without_text: int
    drafts: int
    articles_need_a_model: bool


Progress = Callable[[ImportProgress], None]


class ImportLinkedInExport:
    def __init__(
        self,
        reader: ExportReader,
        ingest_post: IngestPost,
        ingest_article: IngestArticle | None,
        index: IndexArticle,
    ) -> None:
        self._reader = reader
        self._ingest_post = ingest_post
        self._ingest_article = ingest_article
        self._index = index

    def preview(self, path: Path) -> ExportPreview:
        export = self._reader.read(path)
        return ExportPreview(
            posts=len(export.posts) - len(_announcements(export.articles, export.posts)),
            articles=len(export.articles),
            reposts_without_text=export.reposts_without_text,
            drafts=export.drafts,
            articles_need_a_model=bool(export.articles) and self._ingest_article is None,
        )

    def execute(self, path: Path, on_progress: Progress | None = None) -> ImportReport:
        export = self._reader.read(path)
        report = ImportReport(
            reposts_without_text=export.reposts_without_text, drafts=export.drafts
        )
        announces = _announcements(export.articles, export.posts)
        articles = list(export.articles) if self._ingest_article is not None else []
        if export.articles and self._ingest_article is None:
            report.articles_need_a_model = len(export.articles)
        posts = [p for p in export.posts if id(p) not in announces.values()]
        total = len(articles) + len(posts)
        done = 0

        def step(title: str) -> None:
            if on_progress is not None:
                on_progress(ImportProgress(done, total, title))

        for article in articles:
            step(article.title)
            announcement = next(
                (p for p in export.posts if announces.get(id(article)) == id(p)), None
            )
            self._article(article, announcement, report)
            done += 1
        for post in posts:
            step(_title(post.text))
            self._post(post, report)
            done += 1
        if on_progress is not None:
            on_progress(ImportProgress(total, total, ""))
        return report

    def _article(
        self, article: ExportedArticle, announcement: ExportedPost | None, report: ImportReport
    ) -> None:
        assert self._ingest_article is not None
        post_text = announcement.text if announcement else article.title
        if announcement is None:
            report.notes.append(
                f'"{article.title}": no post sharing it was found, so its title stands in '
                "for the announcement. Paste the real one on the article's page."
            )
        command = IngestArticleCommand(
            article_text=article.text,
            post_text=post_text,
            article_url=article.url,
            post_url=announcement.url if announcement else None,
            published_on=article.published_on
            or (announcement.published_on if announcement else None),
        )
        try:
            result = self._ingest_article.execute(command)
        except (ApplicationError, ProviderError, BudgetExceededError) as error:
            report.skipped.append((article.title, str(error)))
            return
        if result.is_update:
            report.articles_updated += 1
        else:
            report.articles_added += 1
        self._index_item(result.article.id, report)

    def _post(self, post: ExportedPost, report: ImportReport) -> None:
        command = IngestPostCommand(text=post.text, url=post.url, published_on=post.published_on)
        try:
            result = self._ingest_post.execute(command)
        except ApplicationError as error:
            report.skipped.append((_title(post.text), str(error)))
            return
        if result.is_update:
            report.posts_updated += 1
        else:
            report.posts_added += 1
        self._index_item(result.post.id, report)

    def _index_item(self, item: NodeId, report: ImportReport) -> None:
        try:
            self._index.execute(item)
        except (ProviderError, BudgetExceededError):
            report.not_indexed += 1


def _announcements(
    articles: Sequence[ExportedArticle], posts: Sequence[ExportedPost]
) -> dict[int, int]:
    """Which post announced which article: the post that shared its link, or links to it
    in its text. Keyed by ``id()`` of the records, which are read once per import."""
    found: dict[int, int] = {}
    used: set[int] = set()
    for article in articles:
        if not article.url:
            continue
        target = canonical_url(article.url)
        for post in sorted(posts, key=lambda p: p.published_on or date.min):
            if id(post) in used:
                continue
            shared = post.shared_url and canonical_url(post.shared_url) == target
            if shared or target in post.text or article.url in post.text:
                found[id(article)] = id(post)
                used.add(id(post))
                break
    return found


def _title(text: str) -> str:
    first = text.strip().splitlines()[0] if text.strip() else ""
    return first[:80] + ("…" if len(first) > 80 else "")
