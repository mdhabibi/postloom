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

With the default local models (since 0.5.0: `snowflake-arctic-embed-m` for search and
`bge-reranker-v2-m3` to decide "not found", both on your computer):

| | 0.1.0 | 0.2.0 | 0.3.0 | 0.4.0 | 0.5.0 |
|---|---:|---:|---:|---:|---:|
| A detail in one article or post: found | 40% | 65% | 63% | 67% | 75% |
| A detail in one comment: found | 60% | 88% | 82% | 82% | 90% |
| A subject in one month: recall | 0.35 | 1.00 | 1.00 | 1.00 | 1.00 |
| A subject across all comments: recall | 0.31 | 0.75 | 0.75 | 0.75 | 0.74 |
| Not in the library: correctly "not found" | 67% | 79% | 96%\* | 96%\* | 92% |
| **All answerable questions: found** | **53%** | **78%** | **76%** | **78%** | **84%** |

\* Overstated; see *What the benchmark missed* below. From 0.5.0, "not found" counts
everything the model would be given.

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

## 0.5.0: accuracy first

Before 0.5.0, the search model and the reranker were the smallest that worked. Following
each question through the pipeline (`scripts/eval/stages.py`) showed where answers were
lost: of 27 answerable questions missed, 19 were a false "not found" (the right passage
was there and the small reranker scored it too low), and the reranker put the right
item first only about half the time. So 0.5.0 compared models, with a budget of about 3
seconds per question and 1 GB of models (`scripts/eval/models.py`, one run per
configuration at 1x and 10x the size, every "not found" bar scored afterwards; shown at
each reranker's balanced bar):

| Search model + reranker, passages it reads | Found 1x / 10x | "Not found" 1x / 10x | Held out "not found" | Seconds (CI) |
|---|---:|---:|---:|---:|
| bge-small + MiniLM, 30 (0.4.0) | 76% / 62% | 96% / 83% | 65% | 0.7 |
| Arctic-M + MiniLM, 40 | 80% / 63% | 92% / 79% | 65% | 0.7 |
| bge-small + m3, 20 | 80% / 65% | 96% / 88% | 95% | 2.9 |
| bge-base + m3, 40 | 84% / 69% | 92% / 83% | 90% | 12 |
| Arctic-M + m3, 40 | 87% / 73% | 92% / 88% | 90% | 12 |
| **Arctic-M + m3, 20 (0.5.0)** | **83% / 71%** | **92% / 88%** | **95%** | **3.0** |

This comparison ran before the fix in *What the benchmark missed*, so its "not found"
columns count articles and posts only; they compare the models fairly with each other.
Counted in full, 0.5.0 says "not found" to 85% of the held-out questions (see *Tuned vs
held out*).

- **The reranker mattered most.** `bge-reranker-v2-m3` is better at telling an answer from
  a passage on the same subject; on the held-out questions without an answer, "not found"
  went from 65% to 90-95% with any search model.
- **The search model mattered at scale.** With ten times the passages, Arctic-M keeps
  the right one among the first 20 more often: 71% found against 65% for bge-small.
- **Reading 40 instead of 20** finds 2-4 points more and takes four times as long.
- Timed on a 4-core CI machine; a recent laptop is faster. The light option, MiniLM
  reading 40 (Settings: *Faster answers with a smaller model*, English only), takes
  under a second.

The cost: about 1 GB of models instead of 150 MB, downloaded once, and about 2 s more
per question. An existing library is indexed once more with the new search model (the
app offers it: *Rebuild now*).

## What the benchmark missed

Measuring the answers themselves (below) showed that some questions without an answer
reached the model although the search had said "not found". postloom adds an overview
of the library (counts, titles, the most active people) to questions about the library
as a whole, and the rule for those was any question with *who*, *which*, *how much*,
*post*, *last*: "Who scored in the last World Cup final?" and "Which conference did I
speak at in Berlin?" got the overview, and with it, an answer. 28 of the 64 questions
without an answer on the benchmark and the first two held-out sets went that way. The
benchmark scored articles and posts only, and the overview is neither, so it counted
those as "not found".

From 0.5.0 the overview comes alone only with counting, listing, ranking, topics, series
and comments waiting for a reply, and every benchmark counts it as given. The "not
found" figures for 0.3.0 and 0.4.0 above were measured the old way and are too high; how
much too high depends on the question's wording, which is why they aren't corrected
after the fact.

## Strictness

How sure postloom must be that the library holds an answer is a setting (Settings, or
`"strictness"` in config.json): **relaxed**, **balanced** (the default) or **strict**.
Each level is measured on every run:

| | Relaxed | Balanced | Strict |
|---|---:|---:|---:|
| Answerable questions: found | 86% | 84% | 81% |
| Not in the library: correctly "not found" | 83% | 92% | 96% |
| *Without the reranker:* found | 70% | 66% | 39% |
| *Without the reranker:* correctly "not found" | 75% | 92% | 100% |

The levels are bars on the reranker's score: −5.5, −4.5 and −3.5 for `bge-reranker-v2-m3`
(−7.0, −6.0 and −5.0 for the light MiniLM). The balanced bar is the one that finds the
most answers while still saying "not found" to at least 9 in 10 of the benchmark's
unanswerable questions at its normal size; it was chosen on this benchmark, so read it
as tuned, not as a held-out result.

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

### 0.5.0, a third set and a fourth, sealed

0.5.0 was measured the same way on two more sets, each from a new writer and each 50
questions (30 with an answer, 20 without). The third (`scripts/eval/heldout-3.toml`) was
written before any 0.5.0 change; it was looked at during the work, so it is held out
from tuning but not unseen. The fourth (`scripts/eval/heldout-4.toml`) was sealed: its
questions were never read, and it was scored once, when 0.5.0 was final (`run.py
--unseal`):

| Answerable found / correctly "not found", 0.5.0 | Benchmark (144) | Held out (40) | Third set (50) | Sealed (50) |
|---|---:|---:|---:|---:|
| Relaxed | 86% / 83% | 100% / 70% | 100% / 35% | 100% / 30% |
| **Balanced** (default) | **84% / 92%** | **100% / 85%** | **100% / 35%** | **100% / 35%** |
| Strict | 81% / 96% | 100% / 85% | 100% / 40% | 100% / 45% |
| *Without the reranker, balanced* | 66% / 92% | 85% / 65% | 93% / 50% | 90% / 35% |

- **Finding answers holds on unseen questions:** every answerable question in the sealed
  set has a right source among those given, at every level.
- **Questions about one month are fixed.** The third set first showed them as the weak
  kind: "What did I write on fine-tuning during May 2026?" got nothing at all (1 of 3).
  Two causes: the reranker judged the whole question, date included, against passages
  that never mention the date, and ranges like "April to May" were read as one month.
  The reranker now judges only the subject among the period's items, and two-month
  ranges are read. Month questions are now found in every set: 4 of 4, 3 of 3 and, on
  the sealed set, 5 of 5.
- **"Not found" for details you never wrote down is still not decided by the search.**
  The sources it hands over for those questions are on the subject; none holds the
  detail ("Which base model did we start the LoRA fine-tune from?"). Deciding that from
  the passage alone is what a reranker cannot do at any bar that keeps answers being
  found. The sealed set agrees with the third: 35%.
- **The model is the second check, and it works with a 7B model.** On the sealed set,
  qwen2.5:7b ends 18 of the 20 questions without an answer in "not found" or a decline;
  qwen2.5:3b, 9 (see *The answers themselves*). So "not found" for these questions is a
  property of the search and the model together; with a small model it is the weakest
  part of postloom.

## The answers themselves

Everything above measures the sources handed to the model. `scripts/eval/answers.py` goes
one step further: it asks a local model through Ollama, as the app does, and scores what
comes back. A detail question is right when the answer holds the fact's key words (a
number, a name, a company); a question without an answer is right when the search says
"not found" or the model declines. It runs on GitHub's 4-core machines without a GPU, in
16 parts (`.github/workflows/answers.yml`):

| Default settings, 0.5.0 | qwen2.5:3b | qwen2.5:7b |
|---|---:|---:|
| Detail questions, benchmark (93): right | 51 (55%) | **61 (66%)** |
| ... wrong or vague | 28 | 11 |
| ... model declined | 14 | 21 |
| Without an answer: "not found" or declined, benchmark (24) | 23 | **23** |
| ... held out (20) | 19 | **20** |
| ... second held-out set (20) | 13 | **19** |
| ... third set (20) | 10 | **17** |
| ... sealed set (20), asked once | 9 | **18** |

An answer declines when it says the sources don't hold the answer: anywhere in an
answer that cites nothing, or in its first sentence when it goes on to name the closest
sources ("The sources don't say which base model was used. [1] and [2] discuss..."). An
earlier version of the scorer counted the second kind as answered; every answer that
changed was read, and all were declines. The score is still mechanical and misses a
few declines worded another way ("No comments on your podcast interviews are mentioned
in the provided sources" is counted as answered), so read it as a floor.

- **No made-up answers to questions off your subjects.** Every off-topic question ends
  in "not found" or a decline with both models.
- **The near-topic details are where the model size matters.** The later sets ask for
  details the library circles around but never gives. The search hands over on-topic
  passages for most of them; the 7B model then says the library doesn't say in 54 of
  60 across the three sets, the 3B model in 32. The app's model setup picks the largest
  model the computer's memory allows (Qwen 3.5 in 4B, 9B or 27B); a larger one is worth
  the memory. The benchmark uses Qwen 2.5 on CPU.
- **Before the overview fix**, the same 3B run answered about 11 of the 24 unanswerable
  benchmark questions, mostly from the library overview (see *What the benchmark missed*).
- "Wrong or vague" is a strict, mechanical score: a correct answer in other words, or one
  that gives the fact with a different unit, counts as wrong. It is a floor.
- Runs vary by a few questions: Ollama on CPU is not fully deterministic, and the same
  7B configuration has scored 61 to 63 right.

## At ten times the size

`scripts/eval/scale.py` builds the one-year library, then adds about 1,100 more articles
and posts: ten earlier years on the same subjects, in the same vocabulary, with their
comments but without the benchmark's facts. Every question keeps its answer, now among
ten times as many passages that look like it (broad questions are left out, since every
earlier post belongs in their answer too):

| Answerable found / correctly "not found" / seconds | 110 items | 1,208 items |
|---|---:|---:|
| Choosing passages as in 0.3.1 (fused order) | 74% / 96% / 0.7 | 58% / 83% / 1.0 |
| 0.4.0: in the reranker's order | 75% / 96% / 0.7 | 61% / 83% / 1.0 |
| Pool of 100, reranker reads 60 | 78% / 96% / 1.2 | 64% / 79% / 1.7 |
| **0.5.0: Arctic-M and m3, reading 20** | **83% / 92% / 1.8** | **71% / 88% / 2.5** |
| 0.5.0 models, pool of 100, reading 60 | 89% / 83% / 5.8 | 75% / 83% / 8.0 |

- **Speed and size hold:** 2.5 seconds per question at 1,200 items with the 0.5.0
  models (a second with the light reranker), a 37 MB index. Memory is the price of the
  larger models: about 2.5 GB at its peak while indexing, against 800 MB before.
- **Accuracy doesn't, fully.** Ten times as many look-alike passages crowd the right one
  out: a fifth fewer answers found, and more near-topic questions answered.
- 0.5.0 closes about half the gap: 71% found at ten times the size, against 61%.
- 0.4.0 keeps the reranker's order (better at both sizes, same speed). The larger pool
  finds a little more but is slower and says "not found" less, so it isn't the default.

## Questions about people

112 more questions are answered by following the graph rather than the text: what one
person said ("What did Lena Okafor say about semantic caching?", 97) and what people
from an organisation said ("What did people from Helios Health say about fine-tuning?",
15), which needs their headlines. Every right article or post is wanted:

| Share of the right articles and posts found (recall) / all of them | 0.3.1 | 0.4.0 | 0.5.0 |
|---|---:|---:|---:|
| What a person said | 0.77 / 23% | 0.87 / 38% | 0.88 / 41% |
| What people from an organisation said | 0.66 / 0% | 0.90 / 27% | 0.86 / 27% |

0.4.0 reads the organisation in people's headlines ("... at Helios Health", "Data
Scientist, Helios Health") and follows it to them, ranks a person's conversations by the
rest of the question, and gives up to 12 of them. These questions are scored apart, so the
headline numbers above stay comparable between releases.

## 0.6.0: questions through the graph

"Who commented on my fine-tuning posts?" is answered by no passage: it starts from a
subject, goes to the articles and posts about it, then to the people who commented and
where they work. Before 0.6.0 the model got the closest comment threads and had to find
and count names across them; it named a third of the people, and invented or dropped
names on questions like "who commented on both X and Y". 0.6.0 reads such a question,
finds the subject's articles and posts (the cross-encoder judging the opening of the best
passage of each of 40), follows the graph from there and gives the model one counted
list with its answer in the first line (see the architecture page).

Three sets of these questions, scored on the answer through a model: right means every
expected name and no wrong one.

- **Generated** (`scripts/eval/hops.py`, 52): who commented on a subject, where they work,
  what a person comments on, who commented on two subjects, who comments most. Answered
  from the benchmark library's own structure, so exact.
- **Held out** (`graph-heldout.toml`, 30) and **sealed** (`graph-sealed.toml`, 32), by a
  separate writer (an AI model) from the library alone, with its own wording and its own
  reading of which posts belong to a subject; also combinations (people from one
  organisation on a subject, a subject in a period) and questions whose answer is nobody.
  The held-out set was looked at during the work: its wording showed where the question
  reader was too narrow, and it was widened in general, not for those sentences. The
  sealed set was not read and was scored once, when the work was final.

| Answers exactly right | 0.5.0 · qwen2.5:7b | 0.6.0 · qwen2.5:7b | 0.5.0 · qwen2.5:3b | 0.6.0 · qwen2.5:3b |
|---|---:|---:|---:|---:|
| Generated (52) | 8 | **43** | 3 | **43** |
| Held out (30) | 7 | **27** | 8 | **24** |
| Sealed (32), scored once | 11 | **25** | 8 | **23** |

("0.5.0" is 0.6.0 with the graph answers turned off, `answers.py --no-graph`, which
answers these questions the way 0.5.0 did.)

- **Model size matters much less.** The counting is done in the graph, so the model's job
  is to say the list it was given; qwen2.5:3b gets as many generated questions right as
  qwen2.5:7b. The model also gets about 1,500 characters instead of about 17,000.
- **The rest of the errors are in finding a subject's articles and posts**, not in the
  model. A subject finds 89 of its 110 articles and posts and takes in 3 of others: the
  posts it misses say little about their subject in their opening ("GPU bills, again."),
  and lowering the bar to reach them takes in far more wrong ones. A missed post can
  drop a person; one taken in by mistake can add one.
- **On the sealed set, the question reader recognised fewer questions:** on several, the
  model got ordinary passages instead of a list (a few sources rather than one), because
  their wording was not one the reader knows. It reads English questions with patterns;
  new ways of asking are where it falls short first.
- **Ordinary questions are unchanged:** the retrieval benchmark, held-out and
  questions-about-people numbers are the same as 0.5.0's, to the question.
- **Cost:** about 2.5 seconds per subject on GitHub's runners (5 when the runners were
  busy), twice that for two subjects; what a person comments on needs no search and is
  instant.

## 0.7.0: any wording, any language

0.6.0 answered questions through the graph when its English patterns recognised them, and
questions in other languages only with the multilingual search setting. 0.7.0 adds two
short calls to the chat model the user already has:

- **Planning.** When the patterns don't read a question, or read it without what it
  starts from (no subject, or one subject where it asks for "both"), and it talks about
  people and the conversation, the model writes the plan as one line of JSON. The plan is
  read strictly: each subject must come from the question's own words and may not be a
  person or organisation in the library; anything unusable leaves the question as it was.
- **Translation.** A question in another language is searched by its English version,
  with the default English search models, and the graph questions are read from it. The
  model answers the question as asked, in its language.

A second separate writer (an AI model, from the library alone) wrote two new sets, each
with an open half (looked at during the work: its wording showed where a partly read
question should go to the model too) and a sealed half, scored once when the work was
final: questions about people in many wordings ("security posts - commenters?", "who
keeps showing up under my LoRA stuff", typos included), and questions written in German
and Persian, ordinary ones and ones about people. "0.6.0" is 0.7.0 with both steps
turned off (`answers.py --as-0.6`).

| Answers exactly right | 0.6.0 · qwen2.5:7b | 0.7.0 · qwen2.5:7b | 0.6.0 · qwen2.5:3b | 0.7.0 · qwen2.5:3b |
|---|---:|---:|---:|---:|
| About people, new wordings, open (30) | 15 | **23** | 13 | **20** |
| About people, new wordings, **sealed (30)** | 11 | **19** | 10 | **19** |
| About people, German and Persian, open (12) | 5 | **9** | 3 | **8** |
| About people, German and Persian, **sealed (12)** | 4 | **8** | 4 | **8** |
| 0.6.0's generated questions (52) | 43 | 43 | 42 | 43 |
| 0.6.0's held-out questions (30) | 27 | 27 | 24 | 25 |

- **The model's plan doesn't take ordinary questions.** Of the 274 ordinary questions in
  the benchmark and its held-out sets, 18 reach the model; qwen2.5:7b plans none of them
  as a question about people, qwen2.5:3b two, and both of those fall back to the ordinary
  search (one names no person, the other names a company as its subject).
- **Ordinary questions are unchanged:** none is translated, and the retrieval benchmark
  gives 0.6.0's numbers at the default setting, question for question.
- **What is left is mostly the subject step:** an article or post missed or taken in by
  mistake changes the list (see 0.6.0). Two other gaps showed in the open set: "just the
  agent articles, not the short posts" is not read as a filter, and a short subject
  ("eval") can find too little to start from.
- **Cost:** one short model call for a question in another language, and one for a
  question about people that the patterns miss; none for anything else.

## In other languages

`scripts/eval/languages.py` builds the library with the multilingual search model and asks
40 benchmark questions in English, German and Persian (30 with an answer, 10 without):

| Found / correctly "not found" | English | German | Persian |
|---|---:|---:|---:|
| 0.3.1: similarity cut-off | 80% / 0% | 53% / 0% | 60% / 0% |
| 0.4.0: multilingual reranker, reading 30 | 77% / 90% | 53% / 100% | 63% / 100% |
| 0.5.0 draft: the same reranker, reading 20 | 77% / 90% | 43% / 90% | 63% / 100% |
| 0.5.0: reading 20 in English, 30 in other languages | 77% / 100% | 50% / 100% | 60% / 100% |

With multilingual search, postloom never said "not found" before. 0.4.0 uses
`bge-reranker-v2-m3` (Apache-2.0, 8-bit, ~570 MB, about 2 s per question on a laptop) to
decide it, with its bar chosen on the English versions. 0.5.0 reads 20 passages to keep
an English question near 3 seconds; a question in another language finds its passage
lower in the list, so it reads 30 (about a second more). That gives two German answers
back and loses one Persian one. Finding answers across languages
is the weaker part: a German or Persian question finds its English passage about half the
time. The library is English; a library written in German is not measured yet.

**0.7.0 translates the question instead** (`answers.py --languages`): the chat model
writes its English version, and the default English models search with it. Measured on
the same 40 questions and on the separate writer's German and Persian questions (14 per
language in each half: 9 with an answer, 5 without):

| Found / correctly "not found" | German | Persian |
|---|---:|---:|
| 0.6.0, multilingual search, benchmark questions (40) | 50% / 100% | 63% / 100% |
| **0.7.0, translated by qwen2.5:7b** | **73% / 100%** | **77% / 100%** |
| **0.7.0, translated by qwen2.5:3b** | **73% / 100%** | **70% / 100%** |
| 0.6.0, the writer's open set (14) | 89% / 20% | 89% / 60% |
| 0.7.0, the writer's open set, qwen2.5:7b | 100% / 20% | 89% / 20% |
| 0.6.0, the writer's **sealed** set (14), scored once | 78% / 60% | 89% / 40% |
| **0.7.0, the writer's sealed set, qwen2.5:7b** | **100%** / 20% | 89% / 40% |
| **0.7.0, the writer's sealed set, qwen2.5:3b** | **100%** / 20% | **100%** / 40% |

- **Answers are found more often**, in both languages, and "Many languages" is no longer
  needed when the writing is English.
- **"Not found" moves like it does in English.** The writer's questions without an answer
  are details close to the library's subjects ("which reranker model exactly?"); with the
  stronger English search, they get on-topic sources more often, and the model then has
  to say the sources don't hold the detail (see *The answers themselves*). On the
  benchmark's own questions without an answer, "not found" stays at 100%.
- **Runs vary with a small model:** an earlier qwen2.5:3b run translated Persian worse
  (53% found on the benchmark questions). A larger model translates more steadily.

## Tried and not kept

- **An extractive question-answering model as the "not found" check**
  (`deepset/tinyroberta-squad2`, trained on SQuAD 2.0, where a third of the questions
  have no answer). On the tuned benchmark it separated answerable from unanswerable
  questions worse than the reranker alone: at 75% correct "not found", it found 32% of
  answers; combined with the reranker it lowered "found" without raising "not found".
- **Removing structural labels from passages** for the reranker (0.3.0): no difference.
- **Asking the model whether the detail is stated before answering** (0.5.0 draft). A
  second call asked whether the passages state the requested detail, and declined if
  not. It cost right answers everywhere: with qwen2.5:7b, 61 → 43 right with the first
  wording; the best wording (quote the sentence that states it) kept 60 against 63
  without the check, and raised "not found" on the second and third sets from 17 to 18
  of 20 each. With qwen2.5:3b every wording lost between 3 and 30 right answers. A 7B
  model already declines these questions on its own once its declines are counted
  correctly, and a small one judges its own sources poorly in either step.
- **Giving the model a graph list together with the usual sources** (0.6.0 draft). With
  the comment threads and the overview beside it, qwen2.5:7b copied part of the list or
  added names from the threads: 26 of 52 generated questions right, against 43 with the
  list alone.
- **Reading whole passages to judge their subject** (0.6.0 draft): the same articles and
  posts found, in twice the time, against reading their first 400 characters.

## What it doesn't show yet

- **Faithfulness, sentence by sentence.** *The answers themselves* checks that the right
  fact is in an answer and that no answer is made up where there is none, by key words;
  whether every sentence of a longer answer is supported by its passages is not scored.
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
