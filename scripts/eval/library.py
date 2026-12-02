"""Build the benchmark library: a year of articles, posts and comments, and the questions
whose right sources are known because we put the answers there.

The library is built through postloom's own use cases, as a user would build it, with
the test fakes standing in for the language model (restoring articles, reading comment
sections, choosing topics). Search uses the embedder you pass, so the same library can
be measured with the real local model or with the fast stand-in used in development.
"""

from __future__ import annotations

import random
import shutil
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from postloom.application.defaults import DEFAULT_TOPICS
from postloom.application.ports.embeddings import EmbeddingProvider
from postloom.application.ports.thread_parser import ParsedMessage, ParsedThread
from postloom.application.use_cases import IngestArticleCommand, IngestPostCommand
from postloom.bootstrap import Container, build_container
from postloom.domain.graph import NodeId
from postloom.settings import Settings, save_settings
from scripts.eval.corpus import GENERIC_COMMENTS, OWNER, OWNER_LINE, PEOPLE, THEMES, Theme
from tests.fakes import (
    FakeChat,
    FakeExtractor,
    FakePostClassifier,
    FakeThreadParser,
    FixedClock,
    part3_extraction,
)

START = date(2025, 12, 1)
DAYS = 364
POSTS_PER_THEME = 8
MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)  # fmt: skip


@dataclass(frozen=True)
class Question:
    kind: str
    """fact, comment, when, broad or absent."""
    text: str
    gold: frozenset[str]
    """Ids of the articles and posts that hold the answer; empty when there is none."""


@dataclass
class Item:
    theme: Theme
    kind: str  # "article" or "post"
    day: date
    title: str
    body: str
    announcement: str = ""
    comments: list[ParsedMessage] = field(default_factory=list[ParsedMessage])
    facts: list[int] = field(default_factory=list[int])
    comment_facts: list[int] = field(default_factory=list[int])
    id: str = ""
    ref: str = ""
    """A01-A30 for articles, P01-P80 for posts, by date: how question writers name it."""

    @property
    def text(self) -> str:
        """What is pasted as the post: the post itself, or the article's announcement."""
        return self.body if self.kind == "post" else self.announcement


def plan(seed: int = 7) -> list[Item]:
    """Every article and post, dated across a year, with the facts placed in them."""
    rng = random.Random(seed)
    articles = [(theme, n) for n in range(3) for theme in THEMES]
    items: list[Item] = []
    for i, (theme, n) in enumerate(articles):
        day = START + timedelta(days=int(i * DAYS / len(articles)) + 3)
        items.append(_article(theme, n, day, rng))
    posts = [(theme, n) for n in range(POSTS_PER_THEME) for theme in THEMES]
    for i, (theme, n) in enumerate(posts):
        day = START + timedelta(days=int(i * DAYS / len(posts)))
        items.append(_post(theme, n, day, rng))
    for item in items:
        _discuss(item, rng)
    items.sort(key=lambda it: it.day)
    counts = {"article": 0, "post": 0}
    for item in items:
        counts[item.kind] += 1
        item.ref = f"{item.kind[0].upper()}{counts[item.kind]:02d}"
    return items


def _article(theme: Theme, n: int, day: date, rng: random.Random) -> Item:
    # Facts 0 and 1 go in the first article, 2 and 3 in the second and third.
    facts = {0: [0, 1], 1: [2], 2: [3]}[n]
    sections: list[str] = []
    headings = list(theme.headings)
    for s, heading in enumerate(headings[:3]):
        lines = rng.sample(theme.filler, 3)
        if s == 1 and n > 0:
            lines.insert(1, theme.near_misses[n - 1])
        placed = [f for f in facts if (facts.index(f) + 1) == s]
        for f in placed:
            lines.insert(rng.randrange(len(lines) + 1), theme.facts[f].text)
        sections.append(f"## {heading}\n\n" + " ".join(lines))
    title = theme.titles[n]
    body = "\n\n".join(sections)
    announcement = f"New article: {title}.\n\n{story(rng)} {story(rng)} Link in the comments."
    item = Item(theme, "article", day, title, body, announcement)
    item.facts = facts
    if n == 0:
        item.comment_facts = [0]
    return item


WHO = ("my manager", "a new teammate", "our designer", "a customer", "the on-call engineer",
       "a student", "our CFO", "a friend from university", "the support lead",
       "an intern")  # fmt: skip
WHERE = ("a design review", "a long train ride", "our Monday stand-up", "a customer call",
         "a hackathon", "a late incident review", "a meetup in Ghent", "a coffee chat",
         "a planning day", "a podcast recording")  # fmt: skip
SINCE = ("the spring release", "the migration", "the last audit", "our seed round",
         "the team offsite", "the new dashboard", "the outage in May", "the reorg",
         "the pilot with two clients", "the summer break")  # fmt: skip
TOOLS = ("a whiteboard", "two notebooks", "one long thread", "a spreadsheet", "three diagrams")


def story(rng: random.Random) -> str:
    """Two sentences only this post has, so no two posts look like edits of each other."""
    who, where, since, tool = (
        rng.choice(WHO),
        rng.choice(WHERE),
        rng.choice(SINCE),
        rng.choice(TOOLS),
    )
    days, tries = rng.randint(2, 40), rng.randint(2, 19)
    first = rng.choice(
        (
            f"{who.capitalize()} brought this up during {where}.",
            f"It started with {who} asking a sharp question at {where}.",
            f"During {where}, {who} challenged how we did this.",
            f"{days} days after {since}, {who} noticed something odd.",
            f"I first heard about it from {who}, right after {since}.",
        )
    )
    second = rng.choice(
        (
            f"We needed {tries} attempts and {tool} before anything worked.",
            f"Since {since} we have changed course {tries} times.",
            f"Sorting it out took {tool}, {days} days and more coffee than I admit.",
            f"My notes from {where} still have {tries} crossed-out ideas.",
            f"Looking back, {tool} would have saved us {days} days.",
        )
    )
    return f"{first} {second}"


LEADS = (
    "Quick one.",
    "Something I learned this week.",
    "Small change, big effect.",
    "From our team retro.",
    "Worth sharing.",
    "A colleague asked me this today.",
    "A note to my future self.",
    "Friday lesson.",
)


def _post(theme: Theme, n: int, day: date, rng: random.Random) -> Item:
    subject = theme.posts[n] if n < len(theme.posts) else f"Back to {theme.phrase} for a moment."
    opening = f"{LEADS[n]} {subject}"
    lines = [story(rng), story(rng), rng.choice(theme.filler)]
    item = Item(theme, "post", day, opening, "")
    if n == 2:
        lines.insert(1, theme.facts[4].text)
        item.facts = [4]
    if n == 6:
        lines.insert(1, theme.facts[5].text)
        item.facts = [5]
    if n == 4:
        lines.append(theme.near_misses[2])
    if n in (1, 3, 5):
        item.comment_facts = [{1: 1, 3: 2, 5: 3}[n]]
    item.body = f"{opening}\n\n" + " ".join(lines) + "\n\nWhat would you do?"
    return item


def _discuss(item: Item, rng: random.Random) -> None:
    """Comments under the item, from people who follow its theme, with replies."""
    crowd = [name for name, (_, themes) in PEOPLE.items() if item.theme.key in themes]
    count = rng.randint(4, 10)
    messages: list[ParsedMessage] = []
    facts = [item.theme.comment_facts[c] for c in item.comment_facts]
    texts: list[tuple[str, str]] = [(f.person, f.text) for f in facts]
    while len(texts) < count:
        who = rng.choice(crowd)
        what = rng.choice(item.theme.comments if rng.random() < 0.7 else GENERIC_COMMENTS)
        texts.append((who, what))
    rng.shuffle(texts)
    for who, what in texts:
        top = len(messages)
        messages.append(
            ParsedMessage(
                author_name=who,
                author_headline=PEOPLE[who][0],
                text=what,
                posted_label=f"{rng.randint(1, 9)}w",
            )
        )
        if rng.random() < 0.35:
            first = who.split()[0]
            reply = rng.choice(
                (f"Thanks, {first}!", f"Good point, {first}.", f"Agreed, {first}. More soon.")
            )
            messages.append(
                ParsedMessage(
                    author_name=OWNER,
                    author_headline=OWNER_LINE,
                    is_post_author=True,
                    text=reply,
                    posted_label="1w",
                    thread=top,
                    reply_to=top,
                )
            )
    item.comments = messages


def questions(items: list[Item]) -> list[Question]:
    """Questions with known answers, asked in other words than the text uses."""
    out: list[Question] = []
    for theme in THEMES:
        mine = [it for it in items if it.theme is theme]
        for f, fact in enumerate(theme.facts):
            holder = next(it for it in mine if f in it.facts)
            out.append(Question("fact", fact.question, frozenset({holder.id})))
        for c, said in enumerate(theme.comment_facts):
            holder = next(it for it in mine if c in it.comment_facts)
            out.append(Question("comment", said.question, frozenset({holder.id})))
        # The month of its second article: everything on the theme from that month.
        when = next(it for it in mine if it.kind == "article" and it.title == theme.titles[1]).day
        same_month = {
            it.id for it in mine if (it.day.year, it.day.month) == (when.year, when.month)
        }
        month = f"{MONTHS[when.month - 1]} {when.year}"
        out.append(
            Question(
                "when", f"What did I write about {theme.phrase} in {month}?", frozenset(same_month)
            )
        )
        out.append(
            Question(
                "broad",
                f"What have people said in the comments about {theme.phrase}?",
                frozenset(it.id for it in mine if it.comments),
            )
        )
    from scripts.eval.corpus import UNANSWERABLE

    out += [Question("absent", q, frozenset()) for q in UNANSWERABLE]
    return out


def build(home: Path, embedder: EmbeddingProvider, seed: int = 7) -> list[Question]:
    """Build the library in ``home`` and return the questions about it."""
    return questions(build_library(home, embedder, seed))


def build_library(home: Path, embedder: EmbeddingProvider, seed: int = 7) -> list[Item]:
    """Build the library in ``home`` and return its items, with their ids."""
    if home.exists():
        shutil.rmtree(home)
    home.mkdir(parents=True)
    save_settings(home, owner_name=OWNER)
    with build_container(Settings.load(home), embedder=embedder, chat=FakeChat()) as c:
        c.seed_topics().execute(DEFAULT_TOPICS)
    items = plan(seed)
    add_items(home, embedder, items)
    return items


def add_items(home: Path, embedder: EmbeddingProvider, items: list[Item]) -> None:
    """Add items to the library in ``home`` as a user would, setting their ids."""
    clock = FixedClock()

    def open_home(**fakes: object) -> Container:
        return build_container(
            Settings.load(home),
            embedder=embedder,
            chat=FakeChat(),
            clock=clock,
            **fakes,  # type: ignore[arg-type]
        )

    for item in items:
        thread = ParsedThread(messages=tuple(item.comments))
        pasted = "\n\n".join(f"{m.author_name}\n{m.text}" for m in item.comments)
        if item.kind == "article":
            extraction = part3_extraction(
                title=item.title,
                body_markdown=item.body,
                summary=f"{item.title}: notes on {item.theme.phrase}.",
                topics=item.theme.topics,
                entities=(),
                series_name=None,
                series_part=None,
            )
            with open_home(
                extractor=FakeExtractor(extraction), thread_parser=FakeThreadParser(thread)
            ) as c:
                added = c.ingest_article().execute(
                    IngestArticleCommand(
                        f"{item.title}\n\n{item.body}", item.announcement, published_on=item.day
                    )
                )
                item.id = added.article.id
                c.index_article().execute(added.article.id)
                if item.comments:
                    drafts = c.preview_comments().execute(NodeId(item.id), pasted, OWNER)
                    c.save_comments().execute(NodeId(item.id), drafts.messages)
        else:
            with open_home(
                post_classifier=FakePostClassifier(item.theme.topics),
                thread_parser=FakeThreadParser(thread),
            ) as c:
                post = (
                    c.ingest_post()
                    .execute(IngestPostCommand(item.body, published_on=item.day))
                    .post
                )
                item.id = post.id
                if item.comments:
                    drafts = c.preview_comments().execute(post.id, pasted, OWNER)
                    c.save_comments().execute(post.id, drafts.messages)
                else:
                    c.index_article().execute(post.id)
        clock.advance(hours=1)


COMPANIES = (
    "Northwind Analytics",
    "Quillbase",
    "Helios Health",
    "Copperline Labs",
    "Fernway Retail",
)
"""Organisations named in commenters' headlines, for questions that go through people."""


def people_questions(items: list[Item]) -> list[Question]:
    """Questions answered by following the graph: a person to the posts they commented
    on, an organisation to the people who work there. Scored apart from questions(),
    so the benchmark's headline numbers stay comparable between releases."""
    said: dict[str, dict[str, Item]] = {}
    for item in items:
        for m in item.comments:
            if m.author_name != OWNER:
                said.setdefault(m.author_name, {})[item.id] = item
    out: list[Question] = []
    for n, (name, where) in enumerate(sorted(said.items())):
        if len(where) < 3:
            continue
        ids = frozenset(where)
        ask = (
            f"What has {name} said in the comments on my posts?",
            f"Where did {name} comment, and what about?",
            f"Show me {name.split()[0]} {name.split()[1]}'s comments.",
        )[n % 3]
        out.append(Question("person", ask, ids))
        for theme in THEMES:
            on = frozenset(i for i, it in where.items() if it.theme is theme)
            if len(on) >= 2:
                out.append(Question("person", f"What did {name} say about {theme.phrase}?", on))
    for company in COMPANIES:
        staff = [name for name, (headline, _) in PEOPLE.items() if company in headline]
        where = {i: it for name in staff for i, it in said.get(name, {}).items()}
        for theme in THEMES:
            on = frozenset(i for i, it in where.items() if it.theme is theme)
            if on:
                out.append(
                    Question("org", f"What did people from {company} say about {theme.phrase}?", on)
                )
    return out
