"""Builds fictional LinkedIn data exports, laid out like the real one, for tests."""

from __future__ import annotations

import csv
import io
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

SHARES_HEADER = ["Date", "ShareLink", "ShareCommentary", "SharedUrl", "MediaUrl", "Visibility"]


@dataclass(frozen=True)
class Share:
    date: str
    text: str
    link: str = ""
    shared: str = ""


@dataclass(frozen=True)
class Page:
    title: str
    paragraphs: tuple[str, ...]
    url: str = ""
    published: str = "2026-03-02 09:15"


def article_html(page: Page) -> str:
    link = f'<a href="{page.url}">{page.title}</a>' if page.url else page.title
    body = "".join(f"<p>{p}</p>" for p in page.paragraphs)
    return (
        f"<html><head><title>{page.title}</title></head><body><h1>{link}</h1>"
        f'<p class="created">Created on {page.published}</p>'
        f'<p class="published">Published on {page.published}</p>'
        f"<div>{body}</div><script>var x = 1;</script></body></html>"
    )


def shares_csv(shares: Sequence[Share]) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(SHARES_HEADER)
    for s in shares:
        writer.writerow([s.date, s.link, s.text, s.shared, "", "MEMBER_NETWORK"])
    return out.getvalue()


def make_export(path: Path, shares: Sequence[Share], pages: Sequence[Page] = ()) -> Path:
    """A .zip like the one LinkedIn sends, with a few files postloom doesn't read."""
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Shares.csv", shares_csv(shares))
        archive.writestr("Profile.csv", "First Name,Last Name\nAlex,Example\n")
        for n, page in enumerate(pages, start=1):
            archive.writestr(f"Articles/Articles/2026-03-0{n} article-{n}.html", article_html(page))
    return path
