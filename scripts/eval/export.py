"""The benchmark library as a reader sees it, for people writing held-out questions.

    PYTHONPATH=. uv run python scripts/eval/export.py > library.md

Every article and post with its reference (A01, P17), date, text and comments. Nothing
about the benchmark's own questions or where its answers were placed.
"""

from __future__ import annotations

from scripts.eval.library import plan


def export() -> str:
    parts = ["# A year of writing\n", "Name answers by reference: A01-A30, P01-P80.\n"]
    for item in plan():
        kind = "Article" if item.kind == "article" else "Post"
        parts.append(f"## {item.ref} · {kind} · {item.day:%d %B %Y}\n")
        if item.kind == "article":
            parts.append(
                f"### {item.title}\n\n{item.body}\n\n**Announcement post:** {item.announcement}\n"
            )
        else:
            parts.append(f"{item.body}\n")
        parts.append("**Comments**\n")
        parts += [
            f"- **{m.author_name}** ({m.author_headline or 'no headline'}): {m.text}"
            for m in item.comments
        ]
        parts.append("")
    return "\n".join(parts)


if __name__ == "__main__":
    print(export())
