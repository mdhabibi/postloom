# How well postloom finds answers

postloom answers questions about your library from passages it finds first. If the right
passage isn't among them, the answer is incomplete; if a weak one gets in, the model may
answer from it. This page measures that step on a realistic library, and says how the
numbers were made so anyone can check them.

## The benchmark

A fictional year of LinkedIn writing, built by `scripts/eval/library.py` through
postloom's own code, the way a user would add it:

- **30 articles and 80 posts** from December 2025 to November 2026, on ten subjects
  (semantic caching, evaluating RAG, agents in production, hybrid search, fine-tuning,
  prompt injection, GPU serving, monitoring, vision models, multilingual NLP);
- **about 800 comments** from 24 invented people, most of them ordinary ("Great
  write-up", "Which model did you use?"), with author replies;
- in each subject, **6 facts** placed in exactly one article or post, **4 facts** in one
  person's comment, and **near misses**: sentences that share the vocabulary but not the
  answer ("we also use a similarity of 0.92 to drop near-duplicate documents").

**144 questions**, asked in other words than the text uses:

| Kind | n | Example |
|---|---:|---|
| A detail in one article or post | 60 | *What similarity cut-off did we pick for treating two questions as the same?* (the text says "a cosine threshold of 0.86 for cache hits") |
| A detail in one comment | 40 | *Who found that the threshold has to be lower for German and Polish?* |
| A subject in one month | 10 | *What did I write about semantic caching in March 2026?* |
| A subject across all comments | 10 | *What have people said in the comments about GPU serving and inference cost?* |
| Not in the library | 24 | *How did we handle GDPR deletion requests in the vector store?* |

Sixteen of the 24 questions without an answer are close to the library's subjects, the
hard case: the passages that come back are on topic, just not an answer.

**What is scored** is the set of articles and posts postloom would hand the model, not
the model's answer, so the numbers don't depend on which model you use and are the same
on every run. A question counts as *found* when a right article or post is among them;
*recall* is the share of right ones given (for questions with several); a question with
no answer scores when nothing is given at all.

## Results

With the default English search model (`BAAI/bge-small-en-v1.5`, on your computer):

| | 0.1.0 | 0.2.0 | 0.3.0 | 0.4.0 |
|---|---:|---:|---:|---:|
| A detail in one article or post: found | 40% | 65% | 63% | 67% |
| A detail in one comment: found | 60% | 88% | 82% | 82% |
| A subject in one month: recall | 0.35 | 1.00 | 1.00 | 1.00 |
| A subject across all comments: recall | 0.31 | 0.75 | 0.75 | 0.75 |
| Not in the library: correctly "not found" | 67% | 79% | 96% | 96% |
| **All answerable questions: found** | **53%** | **78%** | **76%** | **78%** |

0.3.0 moved the default bar for "not found" (see *Strictness* below): two points fewer
answerable questions found, for 17 points more correct "not found". 0.4.0 chooses
passages in the reranker's order (see *At ten times the size*). These are the tuned
numbers; *Tuned vs held out* below says how far they carry to questions asked another
way.

What changed, each step measured on this benchmark before it was kept:

1. **Fused search.** Keyword and meaning results are merged by reciprocal rank fusion,
   from the 40 best of each, instead of taking the 8 closest by meaning alone. Before
   any cut-off, plain meaning search already had the right article or post in its top 20
   for 94% of one-source questions; most misses were the selection, not the search.
2. **A lower bar for evidence, a separate decision for "not found".** In 0.1.0 one
   similarity cut-off (0.68) did both jobs, and was too strict for questions asked in
   other words: the right passage was often first, at 0.63 to 0.67, and was thrown away.
   Now a passage counts as evidence from 0.55, and whether the library holds an answer
   at all is decided by a **cross-encoder** (`ms-marco-MiniLM-L-6-v2`, ~80 MB, runs on
   your computer) that reads the question and the best 30 passages together. Its
   threshold was chosen on this benchmark from five rerankers tried; it adds about half
   a second per question.
3. **Breadth.** The best passage of as many articles and posts as fit comes first; a
   second passage of one only while there is room.
4. **Periods.** "In March", "last month", "since spring", "between May and July", "Q2
   2026": a question about a time is answered from what was published then
   (`src/postloom/domain/periods.py`, no model involved).
5. **Broad questions** ("what have people said about...") get 16 sources, one per
   article or post, instead of 8.

## Strictness

How sure postloom must be that the library holds an answer is a setting (Settings, or
`"strictness"` in config.json): **relaxed**, **balanced** (the default) or **strict**.
Each level is measured on every run:

| | Relaxed | Balanced | Strict |
|---|---:|---:|---:|
| Answerable questions: found | 83% | 78% | 77% |
| Not in the library: correctly "not found" | 75% | 96% | 100% |
| *Without the reranker (multilingual search):* found | 74% | 71% | 55% |
| *Without the reranker:* correctly "not found" | 50% | 67% | 88% |

With the reranker, the levels are bars on its score: −8.0, −5.5 and −4.5. The bars were
recorded for every question at once (`GATE` lines in the run's log): every balanced bar
from −6.0 to −4.7 says "not found" to 23 of the 24 unanswerable questions, and −5.5
sits in the middle of that range rather than at an edge. They were still chosen on this
benchmark, so read them as tuned, not as held-out results.

The one unanswerable question balanced still answers, *"Did anyone comment on my podcast
interview?"*, reaches the reranker with a comment thread under an announcement post. Taking
the structural labels ("Comments: thread started by...", "Announcement post") out of the
passages was tried and made no difference, so the cause is not those labels.

## Tuned vs held out

The settings above were chosen on the benchmark's own questions. To see how much of that
is fitted to their wording, 40 more questions were written by a separate writer who saw
only the library (`scripts/eval/export.py`), never the benchmark's questions: 20 with
an answer, 14 without one but close to the library's subjects, and 6 off-topic
(`scripts/eval/heldout.toml`, [how they were written](../scripts/eval/HELDOUT.md)). They
are never used to choose a setting. Both sets are scored on every run:

| Answerable found / correctly "not found" | Benchmark (144) | Held out (40) | Sealed (40) |
|---|---:|---:|---:|
| Relaxed | 83% / 75% | 100% / 45% | 100% / 30% |
| **Balanced** (default) | **78% / 96%** | **100% / 70%** | **95% / 30%** |
| Strict | 77% / 100% | 100% / 80% | 95% / 30% |
| *Without the reranker, balanced* | 71% / 67% | 90% / 45% | 95% / 30% |

*Held out* was written for 0.3.1; *Sealed* is a second set from a new writer, made
before any 0.4.0 change was measured and scored once, when 0.4.0 was final (`run.py
--unseal`).

What this shows:

- **Finding the answer holds up.** Every answerable held-out question had a right source
  among those given, at every level.
- **"Not found" was fitted to the benchmark's wording.** The off-topic questions all get
  "not found"; of the 14 near-topic ones, 6 still get sources at the default. 96% is
  what the tuned set says; about 70% is the better estimate for questions asked another
  way.
- **Why.** The cross-encoder judges whether a passage is *about* the question, not
  whether it *answers* it. "Which reranker model did we use?" finds passages about
  rerankers, including comments asking exactly that, and the library never says which.

One change was decided before measuring it, and kept: the "not found" check now ignores
sentences that are questions, since a comment asking the user's question is the closest
match a cross-encoder can find and no answer. It changed no default number (76/96 and
100/70), raised strict on the held-out set from 75% to 80% and relaxed on the benchmark
from 71% to 75%, and lowered nothing. It did not fix the reranker question.

The held-out results have now been seen once, after that single change. Further
changes to "not found" will need fresh held-out questions to be judged fairly.

**The sealed set confirms it, more sharply.** Its writer leaned on the hardest kind of
unanswerable question: a detail the library circles around but never gives ("Which base
model did we start our fine-tune from?", "What temperature do we run the LLM judge at?",
the reranker commenters keep asking about). All 6 off-topic questions get "not found";
none of the 14 near-topic ones do. Finding answers holds (95%). So, measured three ways:
postloom reliably says "not found" for questions *off* your subjects, and not for a
specific detail *on* them that you never wrote down. For those, the sources it hands the
model are on topic but don't hold the answer, and the model is told to answer only from
them; how often it then says so is not measured here.

## At ten times the size

`scripts/eval/scale.py` builds the one-year library, then adds about 1,100 more articles
and posts: ten earlier years on the same subjects, in the same vocabulary, with their
comments but without the benchmark's facts. Every question keeps its answer, now among
ten times as many passages that look like it (broad questions are left out, since every
earlier post belongs in their answer too):

| Answerable found / correctly "not found" / seconds | 110 items | 1,208 items |
|---|---:|---:|
| Choosing passages as in 0.3.1 (fused order) | 74% / 96% / 0.7 | 58% / 83% / 1.0 |
| **0.4.0: in the reranker's order** | **75% / 96% / 0.7** | **61% / 83% / 1.0** |
| Pool of 100, reranker reads 60 | 78% / 96% / 1.2 | 64% / 79% / 1.7 |

- **Speed and size hold:** about a second per question at 1,200 items, a 29 MB index and
  under 800 MB of memory with both local models loaded.
- **Accuracy doesn't, fully.** Ten times as many look-alike passages crowd the right one
  out: a fifth fewer answers found, and more near-topic questions answered.
- 0.4.0 keeps the reranker's order (better at both sizes, same speed). The larger pool
  finds a little more but is slower and says "not found" less, so it isn't the default.

## Questions about people

112 more questions are answered by following the graph rather than the text: what one
person said ("What did Lena Okafor say about semantic caching?", 97) and what people
from an organisation said ("What did people from Helios Health say about fine-tuning?",
15), which needs their headlines. Every right article or post is wanted:

| Share of the right articles and posts found (recall) / all of them | 0.3.1 | 0.4.0 |
|---|---:|---:|
| What a person said | 0.77 / 23% | 0.87 / 38% |
| What people from an organisation said | 0.66 / 0% | 0.90 / 27% |

0.4.0 reads the organisation in people's headlines ("... at Helios Health", "Data
Scientist, Helios Health") and follows it to them, ranks a person's conversations by the
rest of the question, and gives up to 12 of them. These questions are scored apart, so the
headline numbers above stay comparable between releases.

## In other languages

`scripts/eval/languages.py` builds the library with the multilingual search model and asks
40 benchmark questions in English, German and Persian (30 with an answer, 10 without):

| Found / correctly "not found" | English | German | Persian |
|---|---:|---:|---:|
| 0.3.1: similarity cut-off | 80% / 0% | 53% / 0% | 60% / 0% |
| **0.4.0: multilingual reranker** | **77% / 90%** | **53% / 100%** | **63% / 100%** |

With multilingual search, postloom never said "not found" before. 0.4.0 uses
`bge-reranker-v2-m3` (Apache-2.0, 8-bit, ~570 MB, about 2 s per question on a laptop) to
decide it, with its bar chosen on the English versions. Finding answers across languages
is the weaker part: a German or Persian question finds its English passage about half the
time. The library is English; a library written in German is not measured yet.

## Tried and not kept

- **An extractive question-answering model as the "not found" check**
  (`deepset/tinyroberta-squad2`, trained on SQuAD 2.0, where a third of the questions
  have no answer). On the tuned benchmark it separated answerable from unanswerable
  questions worse than the reranker alone: at 75% correct "not found", it found 32% of
  answers; combined with the reranker it lowered "found" without raising "not found".
- **Removing structural labels from passages** for the reranker (0.3.0): no difference.

## What it doesn't show yet

- **The answers themselves.** Citations are checked mechanically (a cited passage must
  have been given; uncited answers are marked), but whether the model's sentences are
  faithful to the passages is not scored here.
- **Other languages,** beyond 40 translated questions about an English library (see *In
  other languages*).
- **Your library.** The benchmark is invented. Its own questions were written by the
  same person as its text; the held-out ones by a separate writer, but still an AI
  model, from the same invented library. Real questions are messier; the numbers are a
  floor to improve on, not a promise.
- **Completeness for broad questions** is 0.75: an answer about everything said on a
  subject still sees about three quarters of it. When it reads only part of what
  matched, the answer says so ("the closest 16 of 23 articles and posts").

## Run it yourself

```bash
PYTHONPATH=. uv run python scripts/eval/run.py --embedder local --out .eval
PYTHONPATH=. uv run python scripts/eval/scale.py --embedder local --out .eval   # ~30 min
PYTHONPATH=. uv run python scripts/eval/languages.py --out .eval
```

It downloads the two local models on first run, builds the library in `.eval/home` and
writes `.eval/report.md` with every miss and where the right passage ranked. On GitHub,
the **Retrieval benchmark** workflow runs it (and the languages benchmark) whenever the
retrieval code changes, and **Scale benchmark** runs the ten-times test on demand.
`scripts/eval/compare.py` records several ways of choosing passages side by side, for
trying a new idea before changing the app.
