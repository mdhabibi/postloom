"""Reading LinkedIn's data export: posts from Shares.csv, articles from their HTML pages."""

from __future__ import annotations

import zipfile
from datetime import date
from pathlib import Path

import pytest

from postloom.adapters.linkedin.export_reader import LinkedInExportReader
from postloom.application.errors import ApplicationError
from tests.linkedin_export_support import Page, Share, article_html, make_export, shares_csv

SHARES = [
    Share(
        "2026-02-03 08:01:12",
        "Semantic caching, lesson one.\n\nKey on the template.",
        "https://www.linkedin.com/feed/update/urn:li:share:1",
    ),
    Share("2026-02-10 18:30:00", ""),  # a plain repost: no text of its own
    Share("2026-02-11 07:45:00", '""We tried three rerankers"", she said.'),
]
PAGE = Page(
    "Evaluating retrieval",
    ("Recall@10 is where we start.", "Then we read the misses."),
    url="https://www.linkedin.com/pulse/evaluating-retrieval-alex-example",
)


def test_posts_are_read_with_their_dates_links_and_line_breaks(tmp_path: Path) -> None:
    export = LinkedInExportReader().read(make_export(tmp_path / "export.zip", SHARES))
    first, second = export.posts
    assert first.text == "Semantic caching, lesson one.\n\nKey on the template."
    assert first.published_on == date(2026, 2, 3)
    assert first.url == "https://www.linkedin.com/feed/update/urn:li:share:1"
    assert second.text == '"We tried three rerankers", she said.'
    assert export.reposts_without_text == 1


def test_articles_are_read_from_their_pages(tmp_path: Path) -> None:
    export = LinkedInExportReader().read(make_export(tmp_path / "e.zip", [], [PAGE]))
    (article,) = export.articles
    assert article.title == "Evaluating retrieval"
    assert article.url == PAGE.url
    assert article.published_on == date(2026, 3, 2)
    assert article.text == (
        "Evaluating retrieval\n\nRecall@10 is where we start.\n\nThen we read the misses."
    )


def test_an_unpacked_folder_with_other_capitals_reads_the_same(tmp_path: Path) -> None:
    folder = tmp_path / "Basic_LinkedInDataExport"
    (folder / "ARTICLES" / "Articles").mkdir(parents=True)
    (folder / "shares.CSV").write_text(
        shares_csv(SHARES).replace("ShareCommentary", "sharecommentary"), "utf-8"
    )
    (folder / "ARTICLES" / "Articles" / "a.html").write_text(article_html(PAGE), "utf-8")
    export = LinkedInExportReader().read(folder)
    assert len(export.posts) == 2 and len(export.articles) == 1


def test_files_that_are_not_an_export_are_refused_clearly(tmp_path: Path) -> None:
    other = tmp_path / "photos.zip"
    with zipfile.ZipFile(other, "w") as archive:
        archive.writestr("cat.txt", "meow")
    with pytest.raises(ApplicationError, match="doesn't look like a LinkedIn data export"):
        LinkedInExportReader().read(other)
    broken = tmp_path / "broken.zip"
    broken.write_text("not a zip", "utf-8")
    with pytest.raises(ApplicationError, match=r"isn't a \.zip"):
        LinkedInExportReader().read(broken)
    with pytest.raises(ApplicationError, match="not found"):
        LinkedInExportReader().read(tmp_path / "missing.zip")


def test_unpublished_drafts_are_left_out_and_counted(tmp_path: Path) -> None:
    draft = article_html(PAGE).replace(
        '<p class="published">Published on 2026-03-02 09:15</p>',
        '<p class="published">Published on ---</p>',
    )
    empty = article_html(Page("Untitled", ())).replace("2026-03-02 09:15</p><div>", "---</p><div>")
    folder = tmp_path / "export" / "Articles" / "Articles"
    folder.mkdir(parents=True)
    (folder / "published.html").write_text(article_html(PAGE), "utf-8")
    (folder / "draft.html").write_text(draft, "utf-8")
    (folder / "empty.html").write_text(empty, "utf-8")
    export = LinkedInExportReader().read(tmp_path / "export")
    assert len(export.articles) == 1
    assert export.drafts == 1  # the empty one isn't worth mentioning
