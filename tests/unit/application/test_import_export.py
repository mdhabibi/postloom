"""Importing a LinkedIn export: everything goes through the same path as pasting."""

from __future__ import annotations

from pathlib import Path

from postloom.adapters.linkedin.export_reader import LinkedInExportReader
from postloom.application.defaults import DEFAULT_TOPICS
from postloom.application.use_cases.import_export import ImportLinkedInExport, ImportProgress
from postloom.bootstrap import Container, build_container
from postloom.settings import Settings
from tests.fakes import FakeEmbedder, FakePostClassifier, FixedClock
from tests.home_support import open_home
from tests.linkedin_export_support import Page, Share, make_export

ARTICLE_URL = "https://www.linkedin.com/pulse/semantic-caching-part-3-alex-example"
PAGE = Page(
    "Semantic caching, part 3",
    ("We measured hit rate and quality together.", "LangGraph made the wiring easy."),
    url=ARTICLE_URL,
)


def home(tmp_path: Path) -> Container:
    """A home whose model returns PAGE's own text when reading it."""
    return open_home(
        tmp_path / "home", title=PAGE.title, body_markdown="\n\n".join(PAGE.paragraphs)
    )


SHARES = [
    Share(
        "2026-03-02 09:20:00",
        f"New article: measuring a semantic cache. {ARTICLE_URL}",
        "https://www.linkedin.com/feed/update/urn:li:share:10",
        ARTICLE_URL,
    ),
    Share(
        "2026-03-05 08:00:00",
        "Caching lesson one: flush on template change.",
        "https://www.linkedin.com/feed/update/urn:li:share:11",
    ),
    Share(
        "2026-03-09 08:00:00",
        "Agents lesson two: fewer tools, better plans.",
        "https://www.linkedin.com/feed/update/urn:li:share:12",
    ),
    Share("2026-03-10 08:00:00", ""),
]


def test_an_export_brings_in_articles_with_their_announcements_and_posts(
    tmp_path: Path,
) -> None:
    export = make_export(tmp_path / "export.zip", SHARES, [PAGE])
    seen: list[ImportProgress] = []
    with home(tmp_path) as c:
        c.seed_topics().execute(DEFAULT_TOPICS)
        importer = c.import_linkedin_export()
        preview = importer.preview(export)
        report = importer.execute(export, seen.append)
        posts = sorted(p.text for p in c.repository.list_posts())
        (article,) = c.repository.list_articles()
    assert (preview.posts, preview.articles, preview.reposts_without_text) == (2, 1, 1)
    assert (report.articles_added, report.posts_added, report.reposts_without_text) == (1, 2, 1)
    assert report.skipped == [] and report.notes == []
    # The announcement belongs to the article, not as a post of its own.
    assert len(posts) == 3 and any(ARTICLE_URL in p for p in posts)
    assert article.url == ARTICLE_URL
    assert seen[-1] == ImportProgress(3, 3, "") and seen[0].current


def test_importing_the_same_export_again_changes_nothing(tmp_path: Path) -> None:
    export = make_export(tmp_path / "export.zip", SHARES, [PAGE])
    with home(tmp_path) as c:
        c.seed_topics().execute(DEFAULT_TOPICS)
        c.import_linkedin_export().execute(export)
        again = c.import_linkedin_export().execute(export)
        assert again.skipped == [], again.skipped
        assert (again.posts_added, again.articles_added) == (0, 0)
        assert (again.posts_updated, again.articles_updated) == (2, 1)
        assert len(list(c.repository.list_posts())) == 3


def test_an_article_without_its_announcement_says_so(tmp_path: Path) -> None:
    export = make_export(tmp_path / "export.zip", SHARES[1:2], [PAGE])
    with home(tmp_path) as c:
        c.seed_topics().execute(DEFAULT_TOPICS)
        report = c.import_linkedin_export().execute(export)
    assert report.articles_added == 1 and report.posts_added == 1
    assert "no post sharing it was found" in report.notes[0]


def test_without_a_model_posts_come_in_and_articles_wait(tmp_path: Path) -> None:
    export = make_export(tmp_path / "export.zip", SHARES, [PAGE])
    settings = Settings(home=tmp_path / "home", provider=None, api_key=None)
    with build_container(
        settings,
        embedder=FakeEmbedder(),
        post_classifier=FakePostClassifier(),
        clock=FixedClock(),
    ) as c:
        importer = ImportLinkedInExport(
            LinkedInExportReader(), c.ingest_post(), None, c.index_article()
        )
        assert importer.preview(export).articles_need_a_model
        report = importer.execute(export)
        texts = [p.text for p in c.repository.list_posts()]
    assert report.articles_need_a_model == 1 and report.posts_added == 2
    assert not any(ARTICLE_URL in t for t in texts)  # its announcement waits with it
