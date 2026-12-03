"""Temporary diagnostic: why do some month questions get nothing?"""
import re, sys
from dataclasses import replace
from pathlib import Path
from postloom.adapters.llm.local_embeddings import LocalEmbeddings
from postloom.adapters.llm.local_reranker import LocalReranker
from postloom.bootstrap import build_container
from postloom.settings import Settings
from postloom.application.use_cases.ask_question import statements
from scripts.eval import heldout
from scripts.eval.library import build_library, questions
from tests.fakes import FakeChat

home, models = Path(".eval/home"), Path(".eval/models")
emb = LocalEmbeddings(models)
items = build_library(home, emb)
rer = LocalReranker(models)
asked = [q for q in questions(items) if q.kind == "when"]
for path in (heldout.HELDOUT, heldout.SECOND, heldout.THIRD):
    asked += [q for q in heldout.load(items, path) if q.kind == "when"]
STRIP = re.compile(r"\b(what|did|i|do|we|write|wrote|written|post|posted|put out|publish|published|anything|something|on|about|in|during|from|of|for|the|month|share|shared|say|said)\b|\?", re.I)
settings = replace(Settings.load(home), reranking=True)
with build_container(settings, embedder=emb, chat=FakeChat(), reranker=rer) as c:
    ask = c.ask_question()
    for q in asked:
        period = ask._period(q.text)
        pool = ask._candidates([q.text], period)
        top = pool[: rer.reads]
        full = rer.scores(q.text, [statements(x.text) for x in top]) if top else []
        print(f"\nQ [{q.kind}] {q.text}\n  period={period.label if period else None} pool={len(pool)} items={len({x.item for x in pool})} gold={sorted(q.gold)} bar={rer.bar('balanced')}")
        given = [s.article_id for s in ask.sources(q.text)]
        print("  given:", sorted(set(map(str, given))))
        if not top:
            continue
        subj = " ".join(STRIP.sub(" ", q.text).split())
        if period:
            for m in __import__('postloom.domain.periods', fromlist=['MONTHS']).MONTHS:
                subj = re.sub(rf"\b{m}\b", " ", subj, flags=re.I)
            subj = " ".join(re.sub(r"\b20\d\d\b", " ", subj).split())
        sub = rer.scores(subj, [statements(x.text) for x in top])
        rows = sorted(zip(full, sub, top), key=lambda r: -r[0])[:5]
        print(f"  subject='{subj}' max full={max(full):.2f} max subject={max(sub):.2f}")
        for f, s, x in rows:
            print(f"   {f:6.2f} {s:6.2f} {'*' if str(x.item) in {str(g) for g in q.gold} else ' '} {x.item} sim={x.similarity:.3f} cov={x.coverage:.2f}")
