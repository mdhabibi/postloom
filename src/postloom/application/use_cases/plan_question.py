"""Two small model steps before a question is searched: an English version of a question
asked in another language, and a graph plan for a question about people that the patterns
in ``domain/hops`` don't recognise.

Both are optional help. A reply that is not usable (empty, not English, not the JSON asked
for, a provider error) leaves the question exactly as it was, so a step can only add
answers, never break the ordinary search.
"""

from __future__ import annotations

import json
import re

from postloom.application.errors import ProviderError
from postloom.application.ports.chat import ChatMessage, ChatModel, Role
from postloom.domain.hops import Hop, Target

TRANSLATE_PROMPT = """\
Translate the user's question into natural English, as the same person would ask it in \
English. Keep names of people, companies, products and technical terms exactly as written. \
Keep the meaning, the time period and any numbers. Reply with the English question only: \
no quotes, no explanation."""

PLAN_PROMPT = """\
You read a question that an author asks about their own LinkedIn writing and the people \
who comment on it. Decide whether it asks for a LIST worked out from who commented:

- "people": which people commented, joined in, reacted, replied, engaged, keep showing up; \
also "did anyone from <organisation> comment on X", "did <person> comment on X", "who \
comments most on X", "who commented on both X and Y".
- "organisations": which companies, employers, firms or teams the commenters are from.
- "subjects": what subjects or topics one named person comments on.
- "other": anything else, including what people SAID or ASKED (the content of comments), \
facts from the writing, and counts of articles or posts.

Reply with one line of JSON and nothing else:
{"asks_for": "people" | "organisations" | "subjects" | "other", "subjects": [...], \
"most": true | false}

"subjects" = the one or two subjects of the author's writing the question starts from, in \
a few words each, as the question names them ([] if none). "most" = true only when it asks \
who comments the most.

Examples:
who keeps showing up under my LoRA stuff -> {"asks_for": "people", "subjects": ["LoRA"], \
"most": false}
security posts - which firms are the commenters from? -> {"asks_for": "organisations", \
"subjects": ["security"], "most": false}
Anyone weigh in on both my caching and my agents posts? -> {"asks_for": "people", \
"subjects": ["caching", "agents"], "most": false}
Who's my most active reader on GPU serving? -> {"asks_for": "people", "subjects": \
["GPU serving"], "most": true}
What does Jane Example usually react to? -> {"asks_for": "subjects", "subjects": [], \
"most": false}
What did people say about cache invalidation? -> {"asks_for": "other", "subjects": [], \
"most": false}
What have commenters from Acme shared on my posts? -> {"asks_for": "other", "subjects": \
[], "most": false}
Who suggested using a smaller judge model? -> {"asks_for": "other", "subjects": [], \
"most": false}"""

MAX_SUBJECT_WORDS = 8
_JSON = re.compile(r"\{.*\}", re.DOTALL)
_PEOPLE_WORDS = re.compile(
    r"\b(who|whom|whose|people|persons?|folks|any(one|body)|some(one|body)|every(one|body)|"
    r"readers?|audience|network|followers|commenters?|comm\w+|chim\w* in|weigh\w* in|"
    r"respond\w*|repl(y|ies|ied|ying)|react\w*|engag\w*|discuss\w*|join\w* in|shows? up|"
    r"turns? up|companies|company|organi[sz]ations?|employers?|firms?|teams?)\b",
    re.IGNORECASE,
)
_CONVERSATION_WORDS = re.compile(
    r"\b(comm\w+|chim\w* in|weigh\w* in|respond\w*|repl(y|ies|ied|ying)|react\w*|"
    r"engag\w*|discuss\w*|join\w* in|shows? up|turns? up|readers?|audience|network|"
    r"followers|commenters?|under my|companies|company|organi[sz]ations?|employers?|firms?)\b",
    re.IGNORECASE,
)


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.casefold())


def _in_question(subject: str, question: str) -> bool:
    """A subject the model names must come from the question: each of its words is there
    (as a word or the start of one: "agent" in "agents"), so it can't invent one."""
    asked = _words(question)
    return all(
        any(w.startswith(s) or (len(w) >= 4 and s.startswith(w)) for w in asked)
        for s in _words(subject)
    )


def may_ask_about_people(question: str) -> bool:
    """A cheap first look: only a question that talks about people AND about the
    conversation under the writing is worth a model call to plan."""
    return bool(_PEOPLE_WORDS.search(question) and _CONVERSATION_WORDS.search(question))


def english_version(chat: ChatModel, question: str) -> str | None:
    """The question in English, or None when the model gives nothing usable."""
    try:
        reply = chat.complete(TRANSLATE_PROMPT, [ChatMessage(Role.USER, question)])
    except ProviderError:
        return None
    line = next((x.strip() for x in reply.strip().splitlines() if x.strip()), "")
    line = line.strip("\"'“”«» ").strip()
    if not line or len(line) > 3 * len(question) + 40:
        return None
    letters = [c for c in line if c.isalpha()]
    if not letters or sum(c.isascii() for c in letters) < 0.9 * len(letters):
        return None  # not English: keep the question as asked
    return line


def plan(chat: ChatModel, question: str) -> Hop | None:
    """The graph plan the model reads in the question, or None for any other question."""
    try:
        reply = chat.complete(PLAN_PROMPT, [ChatMessage(Role.USER, question)])
    except ProviderError:
        return None
    found = _JSON.search(reply)
    if found is None:
        return None
    try:
        data = json.loads(found.group(0))
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    asks = str(data.get("asks_for", "other")).strip().lower()  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
    targets = {"people": Target.PEOPLE, "organisations": Target.ORGANISATIONS}
    targets["subjects"] = Target.SUBJECTS
    if asks not in targets:
        return None
    raw = data.get("subjects", [])  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    subjects: list[str] = []
    if isinstance(raw, list):
        for s in raw:  # pyright: ignore[reportUnknownVariableType]
            text = " ".join(str(s).split())  # pyright: ignore[reportUnknownArgumentType]
            if text and len(text.split()) <= MAX_SUBJECT_WORDS and _in_question(text, question):
                subjects.append(text)
    most = data.get("most") is True  # pyright: ignore[reportUnknownMemberType]
    target = targets[asks]
    if target is Target.SUBJECTS:
        return Hop(Target.SUBJECTS, most=most)
    if not subjects and not most:
        return None  # nothing to start from: searched as usual
    return Hop(target, tuple(subjects[:2]), most=most)
