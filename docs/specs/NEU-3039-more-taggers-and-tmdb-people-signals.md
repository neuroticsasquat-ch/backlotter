# NEU-3039 — Explore more NER taggers and TMDB people and franchise signals before the hold-out

**Ticket:** NEU-3039 · **Parent:** NEU-3031 · **Blocked by:** NEU-3037 (done) ·
**Blocks:** NEU-3038 (the hold-out) ·
**Parent spec:** `NEU-3031-end-to-end-split-spike.md` ·
**Builds on:** `../measurements/2026-12-13-neu-3037-exploration.md` ·
**ADRs:** `../adr/0004-clustering-stays-with-the-llm.md`,
`../adr/0008-lexical-only-candidate-retrieval.md`,
`../adr/0033-a-rule-may-reject-a-story-only-the-model-links-one.md`

Written by `/personal:planit NEU-3039` on 2026-12-13, from an interview with Tom. Where this
file and the ticket's description differ, this file governs. Where it and the parent spec
differ, see [Amendments to the parent spec](#amendments-to-the-parent-spec).

## Problem

NEU-3037 compared two taggers as shipped and one fine-tune, and its ranker reads TMDB people
only as exact matches on the top-billed cast and the director. Tom asked that no arrangement
be adopted before more NER models and TMDB's credit and franchise graph are explored. NEU-3038
reads the hold-out once, so anything not explored before it can never be judged on it.

## Facts checked on 2026-12-13

Local copy of production, last ingest run 2026-12-11 01:00 UTC. Training weeks are stories
fetched 2026-11-09 to 2026-12-07.

- **Named credits leak the future.** 78 of the 399 should-publish training stories name a
  person whose TMDB credit was added on or after the story's replay day
  (`catalog.film_credit_change`). For 66 the person is in the top-billed cast or the director,
  which NEU-3037's ranker reads and the replay shows the link model. For 12 stories every
  named credit was added later. A casting story names an actor TMDB adds afterwards.
- **Credit history can be rewound.** `catalog.film_credit_change` runs from 2026-08-12 (6,301
  rows; 973 added and 412 removed in the training weeks). `catalog.film_company_change` runs
  from 2026-09-24. A removed row carries no `character` and no `credit_order`.
- **No training story is a retrieval miss.** A training label can only name a film in
  retrieval's top 20, so every should-publish story's film was offered. All 7,026 stories in
  the window have a candidate set.
- **54 of the 399 should-publish training stories do not carry their film's title in the
  text.** 40 of those are on a film whose title opens with "Untitled". 43 of the 54 name a
  top-billed cast member or the director. Retrieval still offered the film, mostly through a
  placeholder title's subject ("Untitled James Bond Film").
- **232 training stories are labelled production news with no film,** 216 of them flagged as
  about an untracked film. A tracked film retrieval did not offer would be among these.
- **The fixture has 12 hand-labelled retrieval misses:** `about` stories whose film was not
  offered, 6 of them should-publish.
- **People and companies are named often.** Of the 399, 322 name a credited person in full
  (20 only beyond the top-billed cast and director), 100 name a production company and 77 a
  character name. Today's credits, so these counts carry the leak above.
- **No tagger can reach a title recall of 1.** A tagger that tagged every run of words would
  score 0.932 on the fixture (490 of 526 `about` stories) and 0.882 on the training weeks (352
  of 399), by the spec's own matcher (`span_matches`). The rest never name the title. The
  best measured so far are 0.856 on the fixture (NEU-3037's fine-tune) and 0.840 on the
  training weeks (GLiNER as shipped), so more training can gain at most about 0.08 and 0.04.
- **Fine-tuning data covers 767 films.** The 2,182 history stories are all production linked
  before the training weeks, out of 30,576 stories fetched since 2026-06-27. TMDB supplies
  their span labels (the linked film's titles found in the text), not any training text.
- **The index carries the top 3 billed cast** (`_CAST_LIMIT` in
  `src/upmovies/link/retrieval/index.py`), not the top 5 the ticket says.
- **Catalog coverage.** 125,040 crew and 81,634 cast credits; 48,489 cast credits have a
  character. Crew jobs include Producer 21,580, Writer 11,166, Executive Producer 9,877,
  Screenplay 4,110, Original Music Composer 2,141. 665 of 13,243 films have a collection and
  10,116 a production company.
- **Encoder taggers run on CPU.** NEU-3037 tagged the 7,026 training stories in the `ml`
  container, CPU only: GLiNER medium in 15 min 42 s, spaCy `en_core_web_trf` in 10 min 12 s.
- **Spend so far is $44.00 of the $120 cap.** Replaying all twelve explored arrangements on
  the exploration week costs about $25 uncached.
- **ADR-0008 measured talent and collection in the retrieval score** and found each added
  candidates for no recall gain. That was on the fixture, 87% Google News. It was not measured
  on production stories or on untitled films.

## Decisions

**D-3039.1 — Credits are rewound to the story's day, in the export and in the replay.** A
credit counts for a story only if it existed at the cut the replay already uses for that
day: the start of production's link run, else the end of the day. Rewound credits are the
current `film_credit` rows, minus those a `film_credit_change` row added at or after the cut,
plus those one removed at or after it. Production companies are rewound the same way from
`film_company_change`.

- In the replay this is a function beside `without_films_ingested_after` in
  `scripts/replay_arrangement.py`, which rebuilds each indexed film's `director` and `cast`.
  No file under `src/upmovies/` changes.
- `today` and every arrangement are replayed with it. NEU-3038 reads the hold-out with it.
- Known approximations, listed in the doc: a removed credit returns with no character and at
  the end of the billing order; a film's collection is not rewound; a credit added before
  2026-08-12 has no history and counts as always present.

Rejected: rewinding the export only. The link model would still see the actor a casting story
announces, on every arrangement, and the hold-out is read once. Rejected: listing the leak as
an approximation. People signals are this ticket's subject, and a fifth of should-publish
stories carry it.

**D-3039.2 — The taggers compared are NER models. The local LLM is dropped.** Tom is
interested in how NER models fare. Haiku 5.5 stays in the table as the ceiling NEU-3037
measured. The new rows:

| Tagger | As shipped | Fine-tuned |
|---|---|---|
| GLiNER large (`urchade/gliner_large-v2.1`) | yes | yes |
| GLiNER multi (`urchade/gliner_multi-v2.1`) | yes | yes |
| NuNER Zero (`numind/NuNER_Zero`) | yes | yes |
| A GLiNER fine-tuned on news text (such as `EmergentMethods/gliner_medium_news-v2.1`) | yes | yes |
| A GLiNER on a newer encoder (ModernBERT or a bi-encoder variant) | yes | yes |
| Flair OntoNotes large (`flair/ner-english-ontonotes-large`), `WORK_OF_ART` | yes | no |
| DeBERTa token classifier (`microsoft/deberta-v3-base`, BIO tags) | — | yes |
| GLiNER medium, NEU-3037's incumbent | already measured | yes, again (D-3039.4) |

- The model ids are the implementer's to confirm against each model card before running. If a
  named model is gone or cannot be loaded, the nearest current equivalent is used and the doc
  says which. If a library cannot be locked beside the others in `ml/uv.lock`, that tagger is
  left out and the doc says so.
- GLiNER-family taggers are asked for the label "film title" at threshold 0.5, as NEU-3037's
  was. No threshold is tuned.

Rejected: a small instruct model through llama.cpp. It is an LLM standing in for Haiku, not
an NER model, and its licence may not allow production use.

**D-3039.3 — Every trainable tagger is fine-tuned once.** The five GLiNER-family newcomers
and GLiNER medium go through `python -m spike_ml finetune` with NEU-3037's recipe (3 epochs,
learning rate 5e-6, 1e-5 for the span head, focal loss). The DeBERTa classifier is fine-tuned
with the Hugging Face token-classification defaults (3 epochs, learning rate 2e-5). One run
each, no hyperparameter search. Fine-tuning may run on the host for its GPU, from `ml/`'s
lockfile, as the parent spec allows (D-3031.15). Flair is scored as shipped, as spaCy was.

Rejected: fine-tuning only the best newcomers as shipped. A model that does well only once
tuned would drop out untested, which is what this ticket exists to rule out.

**D-3039.4 — Fine-tunes train on the earlier history only.** The 1,807 examples from
production's linked stories fetched before 2026-11-09 (`spike-data/history.jsonl`), none from
the training weeks. The fixture and the training weeks are then both unseen, so a fine-tuned
tagger has an honest training-week title recall and span-step survival. GLiNER medium is
fine-tuned again this way. NEU-3037's fine-tune (trained on 370 training-week stories too)
stays in the table, marked, with no training-week figure. Two further rounds add data from
before 2026-11-09 only: title swapping (D-3039.14) and the Haiku-labelled archive
(D-3039.16).

Rejected: NEU-3037's data. A span step with a tagger trained on the training weeks could
never show it passes the 0.99 bar on them (D-3031.10).

**D-3039.5 — The best tagger is the one with the highest title recall on the fixture's hand
labels.** As shipped and fine-tuned variants compete together, the title-swapped one
(D-3039.14) and the archive-trained ones (D-3039.16) included. Within 0.01, the one with fewer spans per story wins, then the faster
one. NEU-3037's marked fine-tune cannot win, because it has no training-week figure.

**D-3039.6 — The ranker gains TMDB people, company and franchise features.** Read from
rewound credits (D-3039.1):

- a full-name match on any credited person, by credit kind: cast beyond the top 3, director,
  writer, producer, composer;
- a fuzzy person match and a surname-only match ("Villeneuve's next"), the surname counted
  only when it is at least five letters and belongs to one credited person among the story's
  candidates;
- the count of distinct credited people named, and a weighted count by credit kind;
- a character name named;
- a production company named;
- a collection named, fuzzily, and a placeholder title's subject named ("James Bond" for
  "Untitled James Bond Film").

The ranker stays a logistic regression, scored out of fold as in NEU-3037. A gradient-boosted
model is tried only if the logistic regression's recall at 1 does not improve. The cut `k` is
picked again by NEU-3037's rule: the smallest `k` keeping the should-publish film for at
least 0.99 on both populations.

The baseline for "without the new features" is NEU-3037's 12 features refitted on the rewound
rows, so both sides of the comparison read the same credits.

**D-3039.7 — The people source is measured on three pools.** It offers a story the films
whose rewound credits name people found in the story's text. How it scores and cuts is the
implementer's to tune on pools 1 and 2. It never reads a film's title.

1. **The fixture's 12 hand-labelled misses.** Recall: the hand-labelled film is offered.
2. **The 54 no-title should-publish training stories.** Recall: the labelled film is offered
   by the people source alone.
3. **The 232 training stories labelled production news with no film.** Where the people
   source offers a film, Sonnet 5.5 labels the story again through `spike_label.py label`,
   with the people source's films added to its original top 20. A story it now labels
   should-publish is a **find**.

The doc reports each pool's recall, and the mean number of films the source adds per story
over the whole rule-undecided queue, which is the cost ADR-0008 weighed.

Rejected: pools 1 and 2 with no model call. They show the source can re-find films retrieval
already found, not that it recovers a miss on production stories. Rejected: Tom ruling on
pool 3's finds. The training weeks are model-labelled throughout.

**D-3039.8 — The people source joins the arrangements if it finds 4 or more stories.** 4 is
1% of the 399 should-publish stories, the share the survival bar treats as material. At or
over it:

- the finds join `training.labels.jsonl`, and `spike_label.py events` is run again for the
  films they belong to;
- every score on the training weeks is computed against the revised labels, `today`'s
  included;
- the source's films are added to each story's candidates before the ranker, and the
  replayed arrangements read that set.

Under 4, the source is reported and left out of every arrangement.

**D-3039.9 — A no-model identity decider is built and replayed.** Where the ranker's top
film scores at or over a cut-off, that film is the story's film with no link call. Under it,
the identity call runs as before. News value stays with the cluster-news call.

- **The cut-off** is the most aggressive one where the top film is the labelled film for at
  least 0.98 of the stories decided, on the fixture and separately on the training weeks,
  scored out of fold. A story labelled about no film counts as wrong. 0.98 is ADR-0033's
  link-side bar.
- **It is replayed only if it decides at least a quarter** of the stories the identity call
  would otherwise see on the training weeks. Otherwise the doc gives its precision and
  coverage curve and no arrangement is added.
- **The arrangement** is `ranker-identity>cluster-news`: `identity>cluster-news` with the
  decider in front of the identity call.
- **Its verdict has no name in `CONTEXT.md`.** The glossary knows a rule verdict (a
  deterministic rule) and a model verdict (everything else). Naming it is for the ticket that
  ships it, if one does.

Rejected: letting the news-value classifier publish with no model as well. Its AUC on the
fixture is 0.854, so a 0.98 cut-off would cover very few stories.

**D-3039.10 — Span steps are scored again with the best tagger.** The no-span rejecter and
span-pruning are replayed only if they keep at least 0.99 on both populations (D-3031.10).
The untracked-film hint and the ranker's span feature read the best tagger's spans.

**D-3039.11 — Replays: `today`, the shortlist and what is new.** On the exploration week,
2026-11-30 to 2026-12-07, with rewound credits and the best tagger and ranker:

- `today`;
- NEU-3037's five: `news-ranker-haiku`, `identity>cluster-news`,
  `identity>cluster-news-sonnet`, `gate>link-haiku`, `news-ranker-hint`;
- each new arrangement: `ranker-identity>cluster-news` (D-3039.9), `no-span` or `span` if one
  passes (D-3039.10), and the people source's candidate set if it qualifies (D-3039.8).

The six arrangements NEU-3037 left off its shortlist are not replayed. The reply cache is
used as in NEU-3037.

Rejected: replaying all twelve. The other six cost about $14 more uncached and would leave
the hold-out short.

**D-3039.12 — This ticket spends at most $20,** pool 3's Sonnet labels and the archive's
Haiku labels (D-3039.16) included. If the next
call would pass it, stop and ask Tom. That leaves $56 of the $120 cap for NEU-3038.

**D-3039.13 — The shortlist has one slot per idea, and Tom confirms it.** The ideas:

1. the fused call on Haiku 5.5 behind the pre-model steps;
2. news value judged by the cluster call;
3. a news gate before an identity-only link call;
4. no Claude call in the link stage;
5. the best new idea from this ticket: the identity decider, a span step or the people source.

Within an idea the highest event F1 on the exploration week wins. Within 0.03, the week's
noise, the one with the lower projected monthly cost wins. If this ticket produces no new
arrangement, slot 5 goes to the best remaining arrangement that no listed one beats on both
F1 and cost. Every listed arrangement projects under $139 a month (D-3031.13). The doc
proposes the list by this rule, and Tom confirms or changes it before NEU-3038 starts.

Rejected: the top five by event F1. On 68 model-labelled events it favours whichever
arrangements agree with the Sonnet labeller.

**D-3039.14 — Title recall is read against a ceiling, and one title-swapped fine-tune runs if
the best tagger is short of it.**

- **The ceiling** is the title recall of a tagger that tags every run of words in the text:
  the share of stories whose film's title is in the text at all, by `span_matches`. It is a
  row of the tagger table, on both populations.
- **The trigger.** If the best tagger (D-3039.5) trails the ceiling by more than 0.03 on the
  fixture, that tagger is fine-tuned once more, from its shipped checkpoint, on the history
  examples plus title-swapped copies of them.
- **Title swapping.** Each history example is copied four times, and in each copy the title
  span is replaced by the title of a film drawn at random from the catalog, with a fixed
  seed. The context stays a real headline. Films that the fixture's or the training weeks'
  labels name are never drawn, so neither population's titles are trained on.
- One run, same recipe. It is scored on both populations and competes under D-3039.5.

Rejected: matching every TMDB title against the archive. One-word titles ("Up", "Her",
"Wicked") match ordinary words, so the labels would be noisy. Rejected: TMDB overviews or a
bare title list as training text. A tagger learns the context that marks a title, and
neither carries one.

**D-3039.16 — The best three taggers are also fine-tuned on a Haiku-labelled archive.** Tom
asked for it: it is a lot of training data for a small spend.

- **The archive** is every story fetched before 2026-11-09, about 30,600, less the fixture's
  URLs. `spike_export.py` exports it under the guard `history` already has.
- **The labels.** Haiku 5.5 extracts film titles from each story through
  `spike_label.py titles`, as it did for the ceiling. A span counts only where it is found in
  the story's text. For a story production linked, the linked film's TMDB titles found in the
  text are added, as in the history examples.
- **The examples** are every story with at least one span, and as many stories with none,
  drawn with a fixed seed. A story with no span teaches the tagger what is not a title.
- **Who gets it.** After the history-only round (D-3039.3), the three taggers with the
  highest fixture title recall each get one more fine-tune, from the shipped checkpoint, on
  the archive examples. Same recipe. The epochs may be cut to one to keep a run under a
  working day, and the doc says so.
- **Rows.** Each is its own row in the tagger table, beside the same tagger's history-only
  row, and competes under D-3039.5. Title swapping (D-3039.14) is a separate row and is not
  combined with the archive, so the doc shows what each buys.
- **Spend.** About $2.50 by NEU-3037's rate ($0.07 for 937 stories), from this ticket's $20.
  If the first 1,000 stories project the archive over $5, stop and ask Tom.
- **Known limits,** listed in the doc. A tagger taught by Haiku inherits Haiku's misses:
  Haiku's own title recall is 0.888 on the fixture and 0.832 on the training weeks. The
  archive covers the fixture's months, so its stories name many of the fixture's films, and
  the training-week figure is the cleaner of the two.

Rejected: an archive run for every trainable tagger. Seven runs of about fifteen times the
history's length is several days of fine-tuning. Rejected: the best one only, which would not
show whether another model gains more from the larger corpus.

**D-3039.15 — This stays one ticket.** The fuzzy matching on credits and TMDB data is done
here, beside the taggers, as a first pass: enough to show whether the signal exists and to
put it in front of the hold-out. Rejected: a separate spike for it. No pipeline decision is
made before NEU-3038, which this ticket blocks, and the hold-out is read once, so a spike
run later could not be judged on it. Rejected: splitting taggers from the TMDB work for a
smaller review, which costs a second PR over the same harness files.

Left for a deeper spike, only if this first pass shows a signal: nicknames, transliterations
and alias tables for people, and resolving a name several TMDB people share. That spike would
need a fresh hold-out from later weeks.

## What is built

All of it under `ml/`, `scripts/` and `docs/`. No file under `src/upmovies/` changes.

- **`scripts/replay_arrangement.py`:** the credit rewind (D-3039.1); the
  `ranker-identity>cluster-news` arrangement and its cut-off; the people source's candidates
  as an input, if it qualifies.
- **`scripts/spike_export.py`:** rewound credits for the films in each row's candidate set:
  every credited person with credit kind, job and character, the production companies and the
  collection. A side file keyed by film and day is preferred to widening each candidate row,
  since `training.jsonl` is already 155 MB. An `archive` export of every story fetched before
  a date, less the fixture's (D-3039.16). The hold-out guard stays.
- **`scripts/spike_label.py`:** `titles` over the archive, stopping to report the projected
  spend after the first 1,000 stories.
- **`ml/src/spike_ml/`:** the new taggers behind `tag --tagger`; a `finetune` path for the
  DeBERTa classifier; the ceiling in `recall`; title swapping in `finetune` (D-3039.14); the new ranker features (D-3039.6); a `people` command for the people
  source; timing and peak memory for `tag`. `ml/pyproject.toml` and `ml/uv.lock` gain what
  these need. The root `uv.lock` is unchanged.
- **`scripts/spike_score.py`:** the identity decider's precision and coverage, and the people
  source's pool recall.
- **`ml/tests/`:** tests for the rewind's file contract, the surname rule and the people
  source's matcher. A unit test for the rewind function in the harness.

## The measurement doc

`docs/measurements/<date>-neu-3039-taggers-and-people.md`, in the shape of NEU-3037's:

- **Taggers.** One row per tagger and variant: title recall and spans per story on the
  fixture and on the training weeks; CPU seconds per 1,000 stories and peak memory, both
  measured in the `ml` container on the same 1,000 training stories. A ceiling row
  (D-3039.14). Three archive-trained rows (D-3039.16), with the number of examples and the
  labelling spend. Which tagger is best (D-3039.5), whether the title-swapped fine-tune was
  triggered and its row if so, and the span steps' survival with the best tagger.
- **Ranker.** Recall at k with and without the new features, on both populations, on rewound
  credits; the chosen `k`; the coefficients.
- **People source.** The count of no-title should-publish stories, the three pools' recall,
  the number of finds, films added per story, and whether it qualified.
- **Identity decider.** The cut-off, its precision and coverage on both populations, and
  whether it was replayed.
- **Arrangements.** NEU-3037's table for every arrangement replayed here, beside NEU-3037's
  own figures for the same arrangement, so the effect of the rewind is visible.
- **The shortlist** by D-3039.13, each arrangement with its exact configuration as NEU-3037
  gave it, and its projected monthly cost.
- **What NEU-3038 needs:** the frozen tagger, classifier and ranker by file and SHA-256, and
  the people source's parameters if it qualified.
- **Spend,** for this ticket against $20 and for the spike against $120.
- **Approximations,** including D-3039.1's.

## Acceptance criteria

Each is checked in one sitting. Fine-tuning runs for hours, but nothing waits on a schedule.

| Criterion | How it is checked |
|---|---|
| The doc has a tagger row for every model in D-3039.2, as shipped and fine-tuned where the table says so, or says why one is missing | Read the table against D-3039.2 |
| Each row has title recall on both populations, spans per story, CPU time per 1,000 stories and peak memory | Read the table; `python -m spike_ml recall` on the committed command reproduces one row |
| The tagger table has a ceiling row on both populations, and the doc says whether the title-swapped fine-tune was triggered, with its row if it was | Read the table; the best tagger's fixture recall against the ceiling's settles the trigger |
| The three best taggers after the history-only round each have an archive-trained row, and the doc gives the archive's example count and labelling spend | Read the table against the history-only rows' ranking |
| The doc gives ranker recall at k with and without the new features, on both populations, on rewound credits | Read the table; `rank.report.json` matches |
| The rewind is real | The unit test passes; for one named casting story the doc shows the actor absent from the film's cast as exported |
| The doc gives the no-title count and the three pools' recall, the finds, and whether the people source qualified | Read the section |
| The doc gives the identity decider's cut-off, precision and coverage, and whether it was replayed | Read the section |
| `today`, the five shortlisted and each new arrangement have an exploration-week score and spend with rewound credits | Read the table; `scripts/spike_score.py replay` on one run reproduces its row |
| The shortlist is stated by D-3039.13 with exact configurations, each under $139 a month | Read the section |
| Tom has confirmed the shortlist | Manual step, below |
| This ticket's spend is at or under $20, and the spike's total is stated against $120 | Read *Spend* |
| No hold-out read | `grep -r -- '--hold-out' docs/measurements/` finds no command run in this ticket |
| The app is untouched | `git diff main --stat -- src/upmovies uv.lock` is empty; `docker compose config --services` does not list the ML service |
| `task test`, `task lint`, `task typecheck` and `task ml:test` pass | Run them |

## Manual steps

- **Tom confirms or changes the shortlist** the doc proposes, before NEU-3038 starts.
- **Only if the $20 ceiling would be passed:** Tom decides whether to raise it.
- **After merge:** copy `spike-data/` and `replays/` to the main checkout, as NEU-3037's
  closing steps did. They are gitignored and NEU-3038 reads them.

## Amendments to the parent spec

The parent spec carries a dated note pointing here. This ticket changes it in four places:

- **D-3031.8** named two taggers and one fine-tune. D-3039.2 to D-3039.5 replace that
  comparison.
- **D-3031.9** gave the ranker "catalog fields already in the index". D-3039.6 adds the
  credit, company and franchise fields.
- **Out of scope, "Retrieval itself".** T, K, the zero-candidate rejection and embeddings
  stay out of scope. A second candidate source keyed on people is now in scope (D-3039.7).
  ADR-0008 stands as the decision in force until NEU-3038 reads the result.
- **D-3031.17** listed three children. NEU-3039 is a fourth, between NEU-3037 and NEU-3038.

D-3031.10 (the 0.99 survival bar), D-3031.13 (under $139 a month), D-3031.14 (the $120 cap)
and the hold-out guard are unchanged.

## Out of scope

- Any read of the hold-out: stories fetched on or after 2026-12-07.
- Any change under `src/upmovies/`, to production routing, or to the app image or
  `/opt/prefect-venv`.
- A local or hosted LLM as a tagger (D-3039.2).
- Hyperparameter search for any tagger, and tuning any tagger's threshold.
- Replaying the six arrangements NEU-3037 left off its shortlist (D-3039.11).
- How a tagger would be deployed. It would need its own service, since ADR-0004 keeps ML
  libraries out of the app image. That belongs to the ticket that ships an arrangement.
- **Linking stories as they arrive.** On the training weeks a story waits a median of 13
  hours, 20 at the 90th percentile, between being fetched and getting a link verdict, because
  link runs in the daily chain only. The pre-model steps here are per story and would give
  the same answers at any cadence. Whether to link hourly is NEU-3040, blocked by NEU-3038;
  the cluster call's cost per run is the open question.
- A validation ticket. Nothing here waits on a schedule or a soak.
