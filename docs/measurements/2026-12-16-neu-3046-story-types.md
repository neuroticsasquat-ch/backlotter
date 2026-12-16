# A story-type filter ahead of the cluster call — 2026-12-16

> NEU-3046, spec `docs/specs/NEU-3046-story-type-classifier.md`, which builds on
> `2026-12-15-neu-3045-cluster-pre-steps.md` and `2026-12-15-neu-3056-cluster-extraction.md`.
> Everything is measured on the fixture and on the four training weeks, 2026-11-09 to
> 2026-12-07. No story fetched on or after 2026-12-07 (the hold-out, D-3031.3) was read: no
> command below passes the hold-out flag, and no replay ran.
>
> - **Date:** 2026-12-16, in the dev containers, plus the host's GPU for the `tuned` fine-tunes.
> - **Data:** the spike's existing exports and Sonnet labels under the gitignored `spike-data/`,
>   not re-exported. The new story-type labels, vectors, models and score files are under
>   `spike-data/types/` and `spike-data/dupes/`. None is committed: they hold story text.
> - **These are model labels.** Every training-week figure is scored against Sonnet 5.5's news
>   labels (`training.labels.3039.jsonl`). The types are Haiku 5.5's, apart from the fixture's
>   hand types.

## Outcome

- **No.** No filter passes D-3046.8's bar. The best, `after-link.words.type`, saves an estimated
  **3.9%** of the cluster cost on `skip`, against a bar of 10%. The spike ends here: there is no
  winner, so no freeze commit, no rulings check and no replay (D-3046.8 to D-3046.11).
- **Types beat the plain news value at the top, not across the board.** The best `type` filter
  saves 3.9%, the best `news` filter 2.1% (`after-link.tuned.news`). Types win for `words` in
  both positions and for `average`. News value wins for `embed` and `tuned` after the link.
- **Every `replace` filter but one costs more than today's classifier.** To keep 0.99 of the
  fixture's 283 should-publish stories, their cut-offs fall almost to zero, and they let in
  19 to 37 stories today's classifier rejects. Only `replace.words.type` saves anything (3.7%).
- **The bar is reachable in principle.** A perfect filter, rejecting all 304 no-news stories in
  the population and keeping every should-publish one, would save 28.9%. The best filter rejects
  52 of the 304 at the 0.99 keep rate.
- **The label check passed on the first prompt:** Haiku's news value agrees with the fixture's
  hand labels on **0.808** of the 499 stories (bar 0.80). Its type agrees on 0.579.
- **Spend: $2.14 of the $10 cap**, all Haiku labelling (§ *Spend*).

## The label check (D-3046.4)

`spike_label.py types-check` on the fixture, one prompt:

| Prompt | News value agreement | Type agreement |
|---|---|---|
| first (`TYPE_INSTRUCTIONS`) | **0.8076** (403 of 499) | 0.5792 |

Agreement uses identity, so a Haiku null against a hand `false` counts as a disagreement. The
commonest type confusions (hand → Haiku) were `other-no-news` → `first_look` (25) and
`reaction` → `other-no-news` (23).

The 12 news types are `_VALID_TYPES` in `src/upmovies/link/cluster.py`. A director or crew change,
a cancellation and a trailer announced but not released fall under `other`.

## The labels (D-3046.3)

Every story got a label. News value comes from the hand label, then Sonnet's, then Haiku's. Type
comes from the fixture's hand type (on its 499 `about` stories with a news value), then Haiku's.

| Source | Fixture | Training weeks | Archive |
|---|---|---|---|
| News value: hand | 499 | — | — |
| News value: Sonnet | — | 1,903 | — |
| News value: Haiku | 676 | 5,123 | 30,520 |
| Type: hand | 499 | — | — |
| Type: Haiku | 676 | 7,026 | 30,520 |
| Contradictory (left out of type training) | 0 | 128 | 0 |

A contradictory story is one whose type says news while its news value says no, or the reverse.

Stories per type:

| Type | Fixture | Training | Archive |
|---|---|---|---|
| announced | 16 | 98 | 478 |
| casting | 67 | 233 | 964 |
| collection_attached | 0 | 0 | 2 |
| company_attached | 4 | 133 | 698 |
| company_removed | 0 | 1 | 1 |
| first_look | 7 | 60 | 297 |
| other | 30 | 91 | 333 |
| production_start | 8 | 12 | 82 |
| production_wrap | 3 | 9 | 62 |
| release_date | 56 | 63 | 304 |
| trailer | 221 | 99 | 568 |
| coverage | 85 | 673 | 3,313 |
| downstream | 35 | 85 | 200 |
| interview-quote | 76 | 576 | 1,857 |
| not-film | 282 | 3,709 | 16,232 |
| other-no-news | 119 | 504 | 2,297 |
| reaction | 93 | 117 | 419 |
| roundup | 66 | 442 | 1,720 |
| streaming-move | 7 | 121 | 693 |

`collection_removed` was never given.

## The type models (D-3046.5)

Out of fold, five folds (D-3046.7). The training weeks' types are Haiku's own, so the fixture's
hand types are the better guide. `after-link` models are trained and scored without `not-film`
stories.

| Model | Training macro F1 | Training accuracy | Fixture macro F1 | Fixture accuracy |
|---|---|---|---|---|
| replace.words | 0.546 | 0.758 | 0.291 | 0.417 |
| replace.embed | 0.384 | 0.621 | 0.288 | 0.411 |
| replace.tuned | 0.567 | 0.758 | 0.361 | 0.525 |
| replace.average | 0.589 | 0.768 | 0.338 | 0.483 |
| after-link.words | 0.581 | 0.697 | 0.336 | 0.497 |
| after-link.embed | 0.418 | 0.546 | 0.320 | 0.473 |
| after-link.tuned | 0.578 | 0.715 | 0.372 | 0.553 |
| after-link.average | **0.609** | 0.728 | **0.376** | 0.545 |

Precision / recall per type on the fixture's hand types (n is the hand count):

| Type | n | replace.words | replace.embed | replace.tuned | replace.average | after-link.words | after-link.embed | after-link.tuned | after-link.average |
|---|---|---|---|---|---|---|---|---|---|
| announced | 1 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 |
| casting | 46 | 0.88 / 0.30 | 0.94 / 0.33 | 0.88 / 0.61 | 0.91 / 0.46 | 0.83 / 0.41 | 0.85 / 0.37 | 0.82 / 0.67 | 0.90 / 0.57 |
| downstream | 29 | 0.29 / 0.07 | 0.13 / 0.10 | 0.00 / 0.00 | 0.17 / 0.03 | 0.22 / 0.07 | 0.11 / 0.07 | 0.00 / 0.00 | 0.14 / 0.03 |
| interview-quote | 49 | 0.67 / 0.61 | 0.57 / 0.43 | 0.61 / 0.73 | 0.78 / 0.73 | 0.60 / 0.71 | 0.55 / 0.47 | 0.56 / 0.86 | 0.71 / 0.76 |
| other | 24 | 0.00 / 0.00 | 0.19 / 0.12 | 0.00 / 0.00 | 0.14 / 0.04 | 0.07 / 0.04 | 0.31 / 0.21 | 0.25 / 0.04 | 0.33 / 0.17 |
| other-no-news | 66 | 0.19 / 0.21 | 0.19 / 0.09 | 0.26 / 0.23 | 0.21 / 0.17 | 0.23 / 0.35 | 0.24 / 0.27 | 0.24 / 0.18 | 0.24 / 0.32 |
| production_start | 7 | 0.67 / 0.29 | 0.50 / 0.29 | 0.67 / 0.29 | 0.67 / 0.29 | 0.50 / 0.29 | 0.40 / 0.29 | 0.50 / 0.29 | 0.67 / 0.29 |
| production_wrap | 2 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 |
| reaction | 78 | 0.50 / 0.09 | 0.46 / 0.27 | 0.71 / 0.37 | 0.64 / 0.27 | 0.55 / 0.22 | 0.48 / 0.38 | 0.71 / 0.38 | 0.62 / 0.38 |
| release_date | 32 | 0.57 / 0.41 | 0.55 / 0.53 | 0.62 / 0.62 | 0.62 / 0.56 | 0.62 / 0.56 | 0.58 / 0.59 | 0.65 / 0.62 | 0.59 / 0.59 |
| roundup | 33 | 0.40 / 0.12 | 0.00 / 0.00 | 0.60 / 0.18 | 0.33 / 0.06 | 0.40 / 0.18 | 0.10 / 0.03 | 0.38 / 0.36 | 0.27 / 0.12 |
| trailer | 132 | 0.84 / 0.92 | 0.82 / 0.89 | 0.88 / 0.95 | 0.85 / 0.97 | 0.82 / 0.95 | 0.79 / 0.90 | 0.86 / 0.95 | 0.84 / 0.97 |

The training weeks' per-type figures, against Haiku's types, are in
`spike-data/types/types.report.json`; the `types` command reproduces them. There, the large
no-news types (`coverage`, `roundup`, `interview-quote`, `streaming-move`) reach 0.7 to 0.9 on
both measures. `downstream` and `other` stay under 0.5 everywhere.

## The filters (D-3046.6, D-3046.8)

The population is 706 training stories that pass today's classifier and have a labelled film:
402 should publish, 304 do not, in 383 batches. Today's estimated cluster cost on `skip` is
$6.89. Kept is the share of should-publish stories kept: training (405) and fixture (283), with
the training losses in brackets, which for `after-link` include today's 3. Out-of-week is the
kept share when the cut-off is picked on three weeks and read on the fourth, pooled.

| Filter | Cut-off | Kept, training | Kept, fixture | Kept, out of week | No-news rejected | Stories removed / added | Calls removed | Cost | Saving |
|---|---|---|---|---|---|---|---|---|---|
| today | 0.05117 | 0.9926 (3) | 1.0000 | 0.9901 | 0 of 304 | 0 / 0 | 0 | $6.89 | 0.0% |
| today, cut-off raised | 0.058658 | 0.9901 (4) | 1.0000 | 0.9901 | 5 of 304 | 6 / 0 | 4 | $6.83 | 0.8% |
| replace.words.news | 0.037824 | 0.9926 (3) | 0.9929 | 0.9901 | 23 of 304 | 25 / 24 | −7 | $6.94 | −0.7% |
| replace.words.type | 0.088572 | 0.9901 (4) | 0.9929 | 0.9901 | 76 of 304 | 79 / 19 | 4 | $6.63 | 3.7% |
| replace.embed.news | 0.001993 | 1.0000 (0) | 0.9929 | 0.9877 | 0 of 304 | 0 / 36 | −19 | $7.18 | −4.2% |
| replace.embed.type | 0.005766 | 1.0000 (0) | 0.9929 | 0.9926 | 7 of 304 | 7 / 36 | −18 | $7.14 | −3.7% |
| replace.tuned.news | 0.002001 | 1.0000 (0) | 0.9929 | 0.9901 | 1 of 304 | 1 / 34 | −19 | $7.17 | −4.0% |
| replace.tuned.type | 0.053455 | 1.0000 (0) | 0.9929 | 0.9901 | 0 of 304 | 0 / 37 | −19 | $7.18 | −4.3% |
| replace.average.news | 0.005357 | 1.0000 (0) | 0.9929 | 0.9901 | 0 of 304 | 0 / 35 | −18 | $7.17 | −4.0% |
| replace.average.type | 0.043533 | 1.0000 (0) | 0.9929 | 0.9901 | 19 of 304 | 19 / 32 | −15 | $7.06 | −2.5% |
| after-link.words.news | 0.038239 | 0.9901 (4) | 0.9965 | 0.9901 | 27 of 304 | 28 / 0 | 3 | $6.76 | 1.9% |
| **after-link.words.type** | 0.098134 | 0.9901 (4) | 1.0000 | 0.9877 | **52 of 304** | 53 / 0 | 9 | $6.62 | **3.9%** |
| after-link.embed.news | 0.014549 | 0.9926 (3) | 0.9929 | 0.9877 | 15 of 304 | 15 / 0 | 5 | $6.79 | 1.4% |
| after-link.embed.type | 0.022519 | 0.9926 (3) | 0.9929 | 0.9901 | 17 of 304 | 17 / 0 | 1 | $6.82 | 1.0% |
| after-link.tuned.news | 0.006996 | 0.9901 (4) | 0.9929 | 0.9852 | 22 of 304 | 23 / 0 | 7 | $6.75 | 2.1% |
| after-link.tuned.type | 0.135757 | 0.9926 (3) | 0.9929 | 0.9827 | 0 of 304 | 0 / 0 | 0 | $6.89 | 0.0% |
| after-link.average.news | 0.022720 | 0.9926 (3) | 0.9929 | 0.9901 | 23 of 304 | 23 / 0 | 6 | $6.76 | 1.9% |
| after-link.average.type | 0.099815 | 0.9926 (3) | 0.9929 | 0.9877 | 39 of 304 | 39 / 0 | 5 | $6.71 | 2.6% |

**Bar met: no.** The bar is 10%; the best saving is 3.9%. With no filter passing, D-3046.8 names
no winner.

Why `replace` loses: the cut-off is the lower of the training and fixture cut-offs, and the
fixture allows only 2 of its 283 should-publish stories to be lost. For six of the eight `replace`
filters the fixture binds, the cut-off falls under 0.06, and the filter keeps stories today's
classifier rejects, which then join the population and cost money.

**A perfect filter** on this population, rejecting all 304 no-news stories and keeping all 402
should-publish ones, would save 28.9% on `skip` and 37.8% on production's prompt. The models,
not the bar, are what fall short.

## The losses

There is no winner, so D-3046's losses section does not apply. For information, the best filter,
`after-link.words.type`, rejects 4 should-publish training stories, 3 of which today's classifier
rejects too. By Haiku's type: `other-no-news` 1, `downstream` 1, `coverage` 1, `interview-quote` 1.

- [other-no-news] 'Tangled' Takes Ciudad de la Luz From Up-and-Coming Studio to Production Must-Stop
- [downstream] Robert Pattinson's James Bond Casting Explained: What It Says About Bond 26, …
- [coverage] Berlin Film Festival to Open with Courtroom Drama 'Zoma,' …
- [interview-quote] Spider-Man: Beyond The Spider-Verse's Record-Breaking New Format Clarified By Producer

All four are stories Haiku types as no-news that Sonnet labels should-publish.

## The rulings check and the replay (D-3046.9 to D-3046.11)

Not run. Both need a winner, and there is none. No freeze commit was made, no model was fitted on
every fold, the 456 ruled stories were not scored and no replay ran. D-3046.11's ship rule does
not apply.

## The saving on production's prompt

Reported, not judged. With costs fitted to NEU-3056's production-prompt runs ($0.008 a call,
$0.007 a should-publish story, $0.007 another), the best filter, `after-link.words.type`, would
save 5.5%, and `replace.words.type` 5.7%. NEU-3045's pre-steps were judged against production's
prompt; under D-3046.14 this spike's bar is `skip`'s.

## Spend (D-3046.12)

| Use | Spend |
|---|---|
| Haiku types, fixture (1,175 stories, one prompt) | $0.10 |
| Haiku types, archive (30,520 stories; projected $1.62 after 1,000) | $1.65 |
| Haiku types, training weeks (7,026 stories) | $0.39 |
| Replays | $0 (none ran) |
| **Total** | **$2.14 of $10** |

The cost fits read NEU-3056's existing replay files and made no call. The fine-tunes ran on the
host's GPU.

## Commands

From the worktree, with `spike-data/` cloned from the main checkout. The scripts run in the backend
container (`docker compose exec -T upmovies-backend …` or `task shell`); `spike_ml` runs through
`task ml:run`, except the `tuned` fine-tunes, which ran on the host's MPS GPU, one at a time, under
`nohup` (`spike-data/types/run-tuned.sh`).

```bash
# Haiku's news value and type, and the label check
python scripts/spike_label.py types --rows spike-data/fixture.jsonl \
    --out spike-data/types/fixture.types.jsonl --cap 0.5
python scripts/spike_label.py types-check --rows spike-data/fixture.jsonl \
    --labels spike-data/types/fixture.types.jsonl
python scripts/spike_label.py types --rows spike-data/archive.jsonl \
    --out spike-data/types/archive.types.jsonl --project-after 1000 --cap 4
python scripts/spike_label.py types --rows spike-data/training.jsonl \
    --out spike-data/types/training.types.jsonl --cap 1.5

# bge-small vectors for the fixture and the archive (the training weeks' exist from NEU-3045)
task ml:run -- embed --encoder bge-small --rows spike-data/fixture.jsonl \
    --out spike-data/dupes/fixture.bge-small.vectors.jsonl
task ml:run -- embed --encoder bge-small --rows spike-data/archive.jsonl \
    --out spike-data/dupes/archive.bge-small.vectors.jsonl

# The 16 filters' out-of-fold scores: words and embed in the container, tuned on the host
W=/work/spike-data
task ml:run -- types --fixture $W/fixture.jsonl --training $W/training.jsonl \
    --archive $W/archive.jsonl --labels $W/training.labels.3039.jsonl \
    --types $W/types/fixture.types.jsonl $W/types/training.types.jsonl $W/types/archive.types.jsonl \
    --vectors $W/dupes/fixture.bge-small.vectors.jsonl $W/dupes/training.bge-small.vectors.jsonl \
        $W/dupes/archive.bge-small.vectors.jsonl \
    --models words embed --out-dir $W/types
nohup sh spike-data/types/run-tuned.sh &   # --models tuned --device mps, per position and target
# A last `types` run with no model left to train writes the averages and types.report.json

# The cost fits, from NEU-3056's replays
python scripts/spike_filter.py fit --runs replays/3056/identity_cluster-news-skip_rep{1,2,3} \
    --out spike-data/types/fit.skip.json
python scripts/spike_filter.py fit --runs replays/3056/identity_cluster-news_rep{1,2,3} \
    --out spike-data/types/fit.control.json

# The filters, the bar and the winner
python scripts/spike_filter.py measure --rows spike-data/training.jsonl \
    --fixture spike-data/fixture.jsonl --labels spike-data/training.labels.3039.jsonl \
    --news-scores spike-data/ml/news.scores.jsonl --scores-dir spike-data/types/scores \
    --types spike-data/types/training.types.jsonl \
    --production-costs spike-data/types/fit.control.json --out spike-data/types/measure.json
```

## Approximations

- **The three costs are the spec's,** fixed in D-3046.8 before any run. `spike_filter.py fit` on
  NEU-3056's three `skip` runs gives $0.0071 a call, $0.0077 a should-publish story and $0.0029
  another. With those, no-news stories cost less to send, and every saving here would be smaller.
- **The fit splits each reply, not each story.** `stories.jsonl` drops a cluster-rejected story's
  film, so a call cannot be joined to its stories. The fit counts each reply's kept and
  `off_topic` stories instead.
- **The training weeks' types are Haiku's,** agreeing with the hand types on 0.58 of the fixture.
  The `type` models learn Haiku's taxonomy, errors included. Haiku's null news value reads as no
  (D-3046.3).
- **`tuned` is one run:** `BAAI/bge-small-en-v1.5`, three epochs, learning rate 2e-5, batch 32,
  256 tokens, seed 0, class-weighted loss, no tuning.
- **`average` averages the three models' scores as log-odds.** Its per-type figures take the
  type from the geometric mean of the three's class probabilities.
- **The losses and the production-prompt saving are given for the best filter,** though the spec
  asks for them only for a winner.
- **"Filter"** is this spike's name, from the spec, for a step ahead of the cluster call. It is not
  a `CONTEXT.md` term, and `CONTEXT.md` does not change: nothing ships.
