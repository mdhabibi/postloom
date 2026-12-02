"""What postloom reads from a LinkedIn data export ("Get a copy of your data").

The export holds what the account owner wrote: their posts (Shares.csv) and their
articles (HTML files). It does not hold comments other people left on those posts; those
are still pasted. The reader that turns the files into these records is an adapter
(postloom.adapters.linkedin.export_reader).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True, slots=True)
class ExportedPost:
    text: str
    url: str | None
    published_on: date | None
    shared_url: str | None = None
    """The link the post shared, if any: an article's address when it announces one."""


@dataclass(frozen=True, slots=True)
class ExportedArticle:
    title: str
    text: str
    """The article as plain text, title first, as if copied from the page."""
    url: str | None
    published_on: date | None


@dataclass(frozen=True, slots=True)
class LinkedInExport:
    posts: tuple[ExportedPost, ...]
    articles: tuple[ExportedArticle, ...]
    reposts_without_text: int = 0
    """Rows in Shares.csv with no text of their own (plain reposts); not imported."""
    drafts: int = 0
    """Articles written but never published; not imported."""


class ExportReader(Protocol):
    def read(self, path: Path) -> LinkedInExport:
        """Read a downloaded export: the .zip file or the folder it unpacks to."""
        ...
