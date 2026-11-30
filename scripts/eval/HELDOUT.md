# Writing held-out questions

postloom's retrieval settings are tuned on the benchmark's own 144 questions, so their
scores fit how those questions are worded. Held-out questions check whether the numbers
hold for questions asked another way. They are only ever measured, never used to choose
a setting.

## What you get

`library.md`: a fictional year of LinkedIn writing by Alex Morgan, an ML engineer. It has
30 articles (A01-A30) and 80 posts (P01-P80), each with its comments. Make it with:

```bash
PYTHONPATH=. uv run python scripts/eval/export.py > library.md
```

**Don't open** `scripts/eval/corpus.py`, `library.py` or the results of a benchmark run.
They contain the benchmark's questions, and seeing them defeats the purpose.

## What to write

Write 30 to 50 questions, the way Alex would ask about their own library:

- **About half that the library answers**: a detail in an article or post, something a
  person said in a comment, what Alex wrote in some period, or what people said about a
  subject across many posts.
- **About a third that it doesn't**, but close to its subjects: things Alex might
  plausibly have written about and didn't. These are the hard ones.
- **A few that are clearly off-topic.**

Ask in your own words. Don't copy phrases from the text if you wouldn't naturally use them.

## How to record them

Put them in `scripts/eval/heldout.toml`, or send them in any form with the references:

```toml
[[question]]
text = "Who was worried about how the cache handles German?"
answers = ["P23"]            # every article (A..) or post (P..) that holds the answer
kind = "comment"             # fact, comment, when, broad or absent (optional)
writer = "B"                 # one letter per writer

[[question]]
text = "Did I ever write about GDPR deletion in the vector store?"
answers = []                 # not in the library
```

For questions about a period or a subject across posts, list every item that belongs.

## How they are scored

The benchmark run reports, for every setting, the benchmark's numbers and the held-out
numbers side by side: answerable questions where a right source was found, and
unanswerable questions that correctly got nothing, with each miss listed. The settings
are not changed in response. If the held-out numbers are lower, that is the result.
