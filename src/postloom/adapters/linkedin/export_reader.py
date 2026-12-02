"""Reads LinkedIn's data export: the .zip from "Get a copy of your data", or its folder.

Only what the account owner wrote is read: posts from ``Shares.csv`` and articles from
the HTML files under ``Articles``. File and column names are matched without regard to
case or folder, since LinkedIn has moved them between export versions. Nothing is
uploaded anywhere: the file is read where it is.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from collections.abc import Iterator
from datetime import date
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath

from postloom.application.errors import ApplicationError
from postloom.application.ports.linkedin_export import (
    ExportedArticle,
    ExportedPost,
    LinkedInExport,
)

SHARES = "shares.csv"
_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_BLOCKS = {"p", "h1", "h2", "h3", "h4", "li", "blockquote", "pre", "div", "br", "figcaption"}


class LinkedInExportReader:
    def read(self, path: Path) -> LinkedInExport:
        files = dict(_files(path))
        shares = next((data for name, data in files.items() if _base(name) == SHARES), None)
        articles = [
            data
            for name, data in sorted(files.items())
            if name.endswith(".html") and "articles" in PurePosixPath(name).parts[:-1]
        ]
        if shares is None and not articles:
            raise ApplicationError(
                "This doesn't look like a LinkedIn data export: it has no Shares.csv and no "
                "Articles folder. Download it from LinkedIn under Settings & Privacy → Data "
                "privacy → Get a copy of your data, with Posts and Articles ticked."
            )
        posts, reposts = _posts(shares) if shares is not None else ((), 0)
        pages = [_page(data) for data in articles]
        return LinkedInExport(
            posts=posts,
            articles=tuple(a for page in pages if (a := _article(page)) is not None),
            reposts_without_text=reposts,
            drafts=sum(1 for page in pages if page.draft and _has_text(page)),
        )


def _files(path: Path) -> Iterator[tuple[str, bytes]]:
    path = path.expanduser()
    if path.is_dir():
        for file in path.rglob("*"):
            if file.is_file() and _wanted(file.name):
                yield file.relative_to(path).as_posix().casefold(), file.read_bytes()
        return
    if not path.is_file():
        raise ApplicationError(f"File not found: {path}")
    try:
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                if not info.is_dir() and _wanted(info.filename):
                    yield info.filename.casefold(), archive.read(info)
    except zipfile.BadZipFile as error:
        raise ApplicationError(
            f"{path.name} isn't a .zip file. Choose the file LinkedIn sent, or the folder "
            "it unpacks to."
        ) from error


def _wanted(name: str) -> bool:
    lowered = name.casefold()
    return lowered.endswith(SHARES) or lowered.endswith(".html")


def _base(name: str) -> str:
    return PurePosixPath(name).name


def _text(data: bytes) -> str:
    return data.decode("utf-8-sig", errors="replace")


def _posts(data: bytes) -> tuple[tuple[ExportedPost, ...], int]:
    rows = csv.DictReader(io.StringIO(_text(data), newline=""))
    posts: list[ExportedPost] = []
    reposts = 0
    for row in rows:
        fields = {(k or "").strip().casefold(): (v or "") for k, v in row.items()}
        text = _commentary(fields.get("sharecommentary", ""))
        if not text:
            reposts += 1
            continue
        posts.append(
            ExportedPost(
                text=text,
                url=fields.get("sharelink", "").strip() or None,
                published_on=_day(fields.get("date", "")),
                shared_url=fields.get("sharedurl", "").strip() or None,
            )
        )
    return tuple(posts), reposts


def _commentary(raw: str) -> str:
    """LinkedIn writes some posts with their quotes doubled and the whole text quoted
    again; undo that, and keep the line breaks."""
    text = raw.replace("\r\n", "\n").strip()
    if len(text) >= 2 and text[0] == text[-1] == '"':
        text = text[1:-1]
    return text.replace('""', '"').strip()


def _day(raw: str) -> date | None:
    found = _DATE.search(raw)
    if not found:
        return None
    try:
        return date(int(found[1]), int(found[2]), int(found[3]))
    except ValueError:
        return None


def _page(data: bytes) -> _ArticlePage:
    page = _ArticlePage()
    page.feed(_text(data))
    page.close()
    return page


def _has_text(page: _ArticlePage) -> bool:
    return bool(_body(page, _title(page)))


def _title(page: _ArticlePage) -> str:
    return page.title.strip() or (page.blocks[0] if page.blocks else "")


def _body(page: _ArticlePage, title: str) -> list[str]:
    return [b for b in page.blocks if b != title and not _is_dateline(b)]


def _article(page: _ArticlePage) -> ExportedArticle | None:
    """A published article, or None for a draft (its page says "Published on ---") or an
    empty page."""
    title = _title(page)
    body = _body(page, title)
    if page.draft or not title or not body:
        return None
    return ExportedArticle(
        title=title,
        text="\n\n".join([title, *body]),
        url=page.url,
        published_on=page.published or page.created,
    )


def _is_dateline(block: str) -> bool:
    return bool(re.match(r"(created|published) on\b", block, re.IGNORECASE))


class _ArticlePage(HTMLParser):
    """Title, link, dates and the text blocks of an exported article page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.url: str | None = None
        self.published: date | None = None
        self.created: date | None = None
        self.draft = False
        """LinkedIn writes "Published on ---" for an article that was never published."""
        self.blocks: list[str] = []
        self._in_title = False
        self._skip = 0
        self._current: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in _BLOCKS:
            self._flush()
        if tag == "a" and self.url is None:
            href = dict(attrs).get("href") or ""
            if "linkedin.com/pulse/" in href:
                self.url = href

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag == "title":
            self._in_title = False
        elif tag in _BLOCKS:
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        if self._in_title:
            self.title += data
            return
        self._current.append(data)

    def close(self) -> None:
        super().close()
        self._flush()

    def _flush(self) -> None:
        block = re.sub(r"\s+", " ", "".join(self._current)).strip()
        self._current = []
        if not block:
            return
        lowered = block.casefold()
        if lowered.startswith("published on"):
            self.published = self.published or _day(block)
            self.draft = _day(block) is None
        elif lowered.startswith("created on"):
            self.created = self.created or _day(block)
        self.blocks.append(block)
