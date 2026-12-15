# Changelog

All notable changes to postloom. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/). Before 1.0, a minor version may change how
data is stored; postloom upgrades your data folder itself when it starts.

## [Unreleased]

## [0.7.0] - 2026-12-15

Any wording, any language: questions about the people who comment are understood however
they are asked, and questions in other languages are answered from your English writing.
Measured on two new sets by a separate writer, each half sealed and scored once; all the
numbers are on the
[benchmark page](https://github.com/mdhabibi/postloom/blob/main/docs/benchmark.md).

### Added
- **Ask in your own language.** A question in German, Persian or another language is
  translated to English by your chat model, searched with the English search models and
  answered in the language you asked in. Answers found, benchmark questions: German 50% →
  73%, Persian 63% → 77% (qwen2.5:7b translating); on the separate writer's sealed German
  questions 78% → 100%. "Many languages" is no longer needed when your writing is English.
- **Questions about people in any wording.** When postloom's own patterns don't recognise
  a question about who commented ("security posts - commenters?", "who keeps showing up
  under my LoRA stuff"), or read it only in part, your chat model plans it. Answers
  exactly right on the sealed set of new wordings: 11 → 19 of 30 with qwen2.5:7b, 10 → 19
  with qwen2.5:3b; in German and Persian, 4 → 8 of 12 with both.
- Benchmarks: `answers.py --languages` (0.6.0's multilingual search against translation),
  `--as-0.6` (both new steps off), `--plans` (which ordinary questions the model would
  plan as about people: none with qwen2.5:7b, of 274).

### Changed
- A person or organisation in the library is never taken as the subject of a question
  about people ("commenters from Helios Health" names who, not what).

## [0.6.0] - 2026-12-07

Questions answered by following the graph: who commented on a subject, where they work,
who commented on two subjects, who comments most, and what one person comments on.
Measured on generated questions and on two sets by a separate writer, one of them sealed
and scored once; all the numbers are on the
[benchmark page](https://github.com/mdhabibi/postloom/blob/main/docs/benchmark.md).

### Added
- **Questions through the graph.** *"Who commented on my fine-tuning posts?"*, *"Which
  companies do the people commenting on my agent posts work at?"*, *"Who commented on both
  caching and security?"*, *"Who comments most on my RAG posts?"*, *"Has anyone from Acme
  commented on my vision posts?"*, *"What does Jane usually comment on?"*, also limited to
  a period. postloom finds the articles and posts on the subject, follows them to the
  people who commented and their organisations, and counts; the model gets that one
  list. Answers exactly right with qwen2.5:7b: 8 → 43 of 52 generated questions, 7 → 27
  of 30 held-out ones, and 11 → 25 of 32 on the sealed set; with qwen2.5:3b, 3 → 43, 8 →
  24 and 8 → 23. About 2.5 seconds per subject. Ordinary questions are answered as before.
- Benchmarks of these questions: `scripts/eval/hops.py` (which sources are given, how
  exact the list is, how a subject finds its articles and posts) and
  `scripts/eval/answers.py --hops` (the answers, through a model; `--no-graph` answers the
  way 0.5.0 did).

### Changed
- Benchmark workflows no longer start when a release tag is pushed.
- The library export for question writers shows each commenter's headline.

## [0.5.0] - 2026-12-03

Accuracy first: larger local models where they measurably find more, fixes for
questions that reached the model after "not found" and for questions about one month,
and a sealed held-out set scored once at the end. All the numbers are on the
[benchmark page](https://github.com/mdhabibi/postloom/blob/main/docs/benchmark.md).

### Changed
- **Better local models by default**: `snowflake-arctic-embed-m` for search and
  `bge-reranker-v2-m3` to decide "not found" and order the passages. On the benchmark,
  answerable questions found 78% → 84%, and 61% → 71% at ten times its size; on the
  held-out questions without an answer, the search says "not found" 90-95% of the time
  against 65% with the 0.4.0 models (both counting articles and posts only; 85% counting
  the overview too, after the fix below). The price: about 1 GB of models instead of 150 MB
  (downloaded once) and about 2 seconds more per question. On a sealed held-out set,
  never read and scored once when the release was final, every answerable question finds
  its source; "not found" for a detail on your subjects that you never wrote down is left
  to the model (35% from the search alone), and qwen2.5:7b then declines 18 of 20.
- **Questions in other languages** let the reranker read 30 passages instead of 20 (about
  a second more): their passage sits lower in the list. German finds 43% → 50%.
- An existing library is indexed once with the new search model: the app says so and
  offers **Rebuild now** (or `postloom reindex`).

### Added
- **Faster answers with a smaller model** (Settings; `POSTLOOM_LIGHT_RERANKER`): the 0.4.0
  reranker, under a second per question, English only, finds fewer answers.
- A benchmark of the answers themselves, through a local model (`scripts/eval/answers.py`):
  with qwen2.5:7b, 66% of detail questions answered right by a strict key-word score, and
  97 of 104 questions without an answer, across the benchmark and four held-out sets, end
  in "not found" or a decline. It counts an answer that declines and then names the
  closest sources as a decline. A model comparison at two library sizes
  (`scripts/eval/models.py`).

### Fixed
- **"Not found" for questions with *who*, *which*, *post* or *last***: they were given
  the library overview even when nothing matched, and the model answered from it ("Who
  scored in the last World Cup final?"). 28 of 64 test questions without an answer went
  that way. The overview now comes alone only with counting, listing and ranking
  questions, and the benchmarks count it, so they can't miss this again; the "not found"
  numbers published for 0.3.0 and 0.4.0 were too high because of it.
- **Questions about one month** ("What did I write on fine-tuning during May 2026?") could
  find nothing: the reranker judged the date against passages that never mention it, and
  "April to May" was read as one month. The subject alone is now judged among that
  period's items, and two-month ranges are read; month questions on the held-out sets
  are found 12 of 12, from 1 of 3.

## [0.4.0] - 2026-12-02

Years of writing in one go, and the benchmark taken further: ten times the size, other
languages, questions about people, and a second held-out set scored once. Some numbers
hold and some don't; all of them are on the
[benchmark page](https://github.com/mdhabibi/postloom/blob/main/docs/benchmark.md).

### Added
- **Import from LinkedIn**: every post and article you've published, from the copy of
  your data LinkedIn gives you (Add → From a LinkedIn export, or `postloom import`).
  What's already in your library is recognised, so importing a newer export only adds
  what's new; an article comes in with the post that shared it.
- **Questions about organisations** follow people's headlines: "What did people from
  Helios Health say about fine-tuning?" finds what everyone working there said.
- Benchmarks at ten times the size, in German and Persian, and for questions about
  people and organisations; a second, sealed held-out set.

### Changed
- **"Not found" in other languages**: with multilingual search, a multilingual reranker
  (bge-reranker-v2-m3, ~570 MB, downloaded on first use) now decides it. Before, postloom
  never said "not found" there; now 9 to 10 times in 10 on the languages benchmark.
- **Questions about a person** rank their conversations by the rest of the question and
  give up to 12: the share of the right posts found rose from 0.77 to 0.87.
- Passages are chosen in the reranker's order: answerable questions found 76% → 78% on
  the benchmark, and 3 points more at ten times its size.

### Known limits
- At ten times the size, fewer answers are found (61% against 75%) while speed holds.
- "Not found" holds for questions off your subjects, not for a specific detail on them
  that you never wrote down: 30% on the sealed held-out set, against 96% on the tuned one.

## [0.3.1] - 2026-12-01

Checking the numbers on questions they were never tuned on. A held-out set of 40
questions, written without seeing the benchmark's own, is now scored next to it on
every run. Finding the right source holds up (100% of answerable held-out questions);
"not found" does not hold up as well: about 70% on held-out questions close to the
library's subjects, against 96% on the tuned set. Both are on the
[benchmark page](https://github.com/mdhabibi/postloom/blob/main/docs/benchmark.md#tuned-vs-held-out).

### Added
- A held-out question set for the retrieval benchmark, its writing guide, and an export
  of the benchmark library for people writing questions.

### Changed
- The "not found" check ignores sentences that are questions: a comment asking the
  user's question is not an answer to it.

## [0.3.0] - 2026-11-29

A better "I don't know", and something to do with it. Questions your library can't
answer now get "not found" 96% of the time on the
[benchmark](https://github.com/mdhabibi/postloom/blob/main/docs/benchmark.md#strictness),
up from 79%, and they're kept as a list of what you haven't written about yet.

### Added
- **Not in your library yet**: questions about your library that found nothing are kept
  on this computer and listed on Home and on their own page, most asked first, as a
  list of what you haven't written about yet. A question leaves the list once it gets
  an answer; forget one, clear them all, or turn it off with `remember_unanswered`.
- **When to say "not found"**: a strictness setting (relaxed, balanced, strict), in
  Settings or as `strictness` in config.json. Each level is measured on the benchmark.

### Changed
- The default bar for "not found" moved, measured on the benchmark: unanswerable
  questions correctly get "not found" 96% of the time, up from 79%, while answerable
  ones find their source 76% of the time, down from 78%.

## [0.2.0] - 2026-11-28

Answers that draw on more of your library, measured. On a new benchmark of a fictional
year of writing (144 questions; [docs/benchmark.md](https://github.com/mdhabibi/postloom/blob/main/docs/benchmark.md)), questions with
an answer find the right article or post 78% of the time, up from 53%, and questions
without one get "not found" 79% of the time, up from 67%.

### Added
- Questions about a period ("in March", "last month", "since spring", "between May and
  July", "Q2 2026") are answered from what was published then.
- Broad questions ("what have people said about...") draw on up to 16 articles and
  posts instead of 8.
- With the English search model, a small local model (~80 MB, downloaded with the first
  question) reads the question with the best passages to decide whether your library
  holds an answer. Turn it off with `"reranking": false` or `POSTLOOM_RERANKING=0`.
- An answer about the whole library says when it read only part of what matched ("the
  closest 8 of 23 articles and posts") and which period it was limited to, and the
  model is told so too.
- A retrieval benchmark (`scripts/eval`), run on GitHub whenever the retrieval code
  changes.

### Changed
- Questions across the library find passages by keyword and by meaning together, merged
  by reciprocal rank fusion, and take the best passage of as many articles and posts as
  fit before a second one of any.
- A passage close in meaning counts as evidence from a lower similarity than before; the
  decision that nothing answers is now made separately (see above).

## [0.1.0] - 2026-11-26

The first public release.

### Your library
- Paste a LinkedIn article and the post that shared it. postloom restores the formatting,
  files it under your topics, links its series and indexes it for search. Stand-alone
  posts get their own page too, with or without a model.
- Paste a post's comment section to save every conversation under it, with who answered
  whom. Review each message before it is saved; pasting again later adds only new ones.
- Mentions: postloom proposes the people, organisations, places, events, projects,
  datasets, methods and links a post or article names, with the sentence that names each,
  and new topics. Only what you confirm enters your graph; every entry can be renamed,
  recategorised, merged or deleted later.
- People: everyone who commented, their headline history, your private notes and every
  conversation you had with them, across all your posts.
- Images and videos: add the pictures, slides and videos you posted. They are found by
  your captions, by what a model sees in an image (including the text in it) and by a
  video's subtitles.
- A Library page with search, filters and sorting, and a graph you can focus on any
  article, topic, person or mention. Everything stays quick with hundreds of articles and
  thousands of people.
- Edit an article's title, summary, topics, series, date and link; delete articles and
  posts; add, rename, merge and remove topics.

### Asking and replying
- Search by meaning and by keyword across articles, posts, comments, images and videos,
  in many languages, including right-to-left scripts and text written with LinkedIn
  "fancy text" converters.
- Chat across the library, about one article or post, or about one person. Answers come
  only from your own content and cite their sources; answers that cite nothing are
  flagged. People, topics and series named in a question are looked up in the graph.
- Reply drafts in your voice, from the article, the whole conversation and what you know
  about the person. postloom never posts anything.

### Your data
- Everything is plain Markdown in an Obsidian-compatible vault, and the vault is the
  source of truth: notes edited in Obsidian are read back, and a lost index is rebuilt
  from the folder, including which links you accepted or dismissed.
- Notes postloom can't read are named and nothing is guessed; files it no longer needs go
  to a trash folder, never deleted; your own notes are never touched.
- Delete a person: erases their profile, notes and every message they wrote, everywhere,
  for data-removal requests.
- Export the whole graph, with where every link came from, as RDF (Turtle or JSON-LD, with
  schema.org, SKOS and PROV-O), as a Cypher script for Neo4j, or as GraphML for Gephi,
  yEd, Cytoscape and NetworkX. The vocabulary is published at
  https://postloom-app.vercel.app/ns.

### Models and cost
- Bring your own key: Gemini, Claude, OpenAI, OpenRouter, any OpenAI-compatible server,
  or free local models with Ollama, set up from Settings without a terminal.
- Free local embeddings for search, in English or many languages.
- A usage page per task and model, and an optional monthly budget that stops paid calls.
  When a provider's small model is overloaded, reading falls back to a larger one.
- `postloom doctor` makes one tiny real call per configured model and explains slow ones.

### Install and use
- One-line installers for macOS, Linux and Windows that need nothing installed first and
  no administrator rights. They add a Postloom icon, update when run again and uninstall
  without touching your data.
- Clear forms that say what to paste and where, a text size setting, light and dark
  themes, and an About page with the license and credits.

### Privacy
- Runs only on your computer and listens only on 127.0.0.1. API keys stay in your data
  folder and are never sent to the browser. No account, no telemetry.

[Unreleased]: https://github.com/mdhabibi/postloom/compare/v0.7.0...HEAD
[0.7.0]: https://github.com/mdhabibi/postloom/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/mdhabibi/postloom/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/mdhabibi/postloom/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/mdhabibi/postloom/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/mdhabibi/postloom/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/mdhabibi/postloom/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/mdhabibi/postloom/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/mdhabibi/postloom/releases/tag/v0.1.0
