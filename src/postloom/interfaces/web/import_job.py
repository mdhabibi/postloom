"""One LinkedIn export import at a time, run in the background so the page can show
progress while hundreds of posts go through the model and the index."""

from __future__ import annotations

import threading
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

from postloom.application.errors import ApplicationError
from postloom.application.use_cases.import_export import (
    ImportLinkedInExport,
    ImportProgress,
    ImportReport,
)

Json = dict[str, Any]


class ImportJob:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._status: Json = {"state": "idle"}

    def status(self) -> Json:
        with self._lock:
            return dict(self._status)

    def start(
        self,
        path: Path,
        borrow: Callable[[], AbstractContextManager[None]],
        importer: Callable[[], ImportLinkedInExport],
    ) -> None:
        """Run the import of ``path`` on its own thread; the file is deleted afterwards."""
        with self._lock:
            if self._status["state"] == "running":
                path.unlink(missing_ok=True)
                raise ApplicationError("An import is already running. Wait for it to finish.")
            self._status = {"state": "running", "done": 0, "total": 0, "current": ""}

        def progress(step: ImportProgress) -> None:
            with self._lock:
                self._status.update(done=step.done, total=step.total, current=step.current)

        def run() -> None:
            try:
                with borrow():
                    report = importer().execute(path, progress)
            except Exception as error:  # reported on the page, not lost in a thread
                with self._lock:
                    self._status = {"state": "failed", "error": str(error)}
            else:
                with self._lock:
                    self._status = {"state": "done", "report": report_view(report)}
            finally:
                path.unlink(missing_ok=True)

        threading.Thread(target=run, name="postloom-import", daemon=True).start()


def report_view(report: ImportReport) -> Json:
    return {
        "posts_added": report.posts_added,
        "posts_updated": report.posts_updated,
        "articles_added": report.articles_added,
        "articles_updated": report.articles_updated,
        "reposts_without_text": report.reposts_without_text,
        "drafts": report.drafts,
        "articles_need_a_model": report.articles_need_a_model,
        "not_indexed": report.not_indexed,
        "skipped": [{"title": t, "why": w} for t, w in report.skipped],
        "notes": list(report.notes),
    }
