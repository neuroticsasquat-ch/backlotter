# Settling near-duplicate stories without a cluster call — 2026-12-15

> NEU-3045, spec `docs/specs/NEU-3045-near-duplicate-cluster-pre-step.md`. Builds on
> `2026-12-14-neu-3039-taggers-and-people.md` (the revised labels and events) and
> `2026-12-14-neu-3047-production-path.md` (the arrangement this would sit in front of).
> Everything is measured on the four training weeks, 2026-11-09 to 2026-12-07. No story
> fetched on or after 2026-12-07 was read: `measure` refuses a row from the hold-out, no
> command below passes the hold-out flag, and Tom's rulings were not read.
>
> - **Date:** 2026-12-15, in the dev containers, CPU only.
> - **No model call.** Spend is $0 of the ticket's $6 (D-3045.10).
> - **Data:** the vectors and the report are under the gitignored `spike-data/dupes/`. None
>   is committed: they hold story text.
> - **These are model labels.** Right and wrong are read against Sonnet 5.5's labels and
>   events as NEU-3039 revised them (`training.labels.3039.jsonl`,
>   `training.events.3039.jsonl`).

## Outcome

- **No, for both cases.** Neither `batch` nor `event` meets D-3045.6's bar with any of the
  three measures. The best is MiniLM on `batch`: out of week it settles 20 of 706 stories
  (2.8%) at precision 0.917, against a bar of 10% at 0.95.
- **The spike ends at step 3 of the sequence.** No settings were frozen, the rulings check
  (D-3045.7) and the replay (D-3045.8) did not run, and D-3045.9's ship rule had nothing to
  decide. No follow-up ticket.
- **Text similarity cannot tell a reaction from the news it reacts to.** At thresholds that
  settle a tenth of the stories, most errors are mixed pairs: an explainer, an opinion piece
  or a roundup that repeats the headline of the scoop it is about. Precision of the settled
  stories never reaches 0.95 at any threshold that settles more than 2.1% of them.
- **`event` is worse than `batch`.** A story that resembles one in the film's earlier events
  is almost never a repeat of it. At every threshold on the 0.05 grid that settles more than 5%
  of the stories, precision is under 0.20. The matches are reactions to the earlier news
  (mixed) or the film's next development (a different event).
- **Release dates are too rare to settle anything,** as the spec found (D-3045.1): 2 groups and
  4 stories in the saved week, 6 production rejections in the four training weeks.
- **Not built:** `replay_arrangement.py --settle`, `spike_dupes.py rulings` and
  `spike_score.py settle`. The spec's sequence only reaches them when a case passes, so they
  would never have run.

## The population (D-3045.6)

The training weeks' stories that score at or over the news classifier's cut-off (0.05117) and
that the labels put on a film. A batch is one film and one `day`.

| | Count |
|---|---|
| Stories | 706 |
| Should publish | 402 |
| True events they fall in | 267 |
| Batches | 383 |
| Batches of one story | 279 |
| Stories by week (from 2026-11-09) | 178, 181, 141, 206 |

279 of the 383 batches hold one story, so `batch` can settle at most 323 stories (45.8%),
whatever the measure.

## The bar (D-3045.6)

Each case and measure, out of week: the threshold is picked on three weeks (the lowest on a
0.01 grid whose settled stories there hold precision 0.95) and scored on the fourth, and the
four folds are pooled. Share is of the 706 stories. Precision is right over right plus wrong;
unscored stories (neither should publish) count as settled but not in precision (D-3045.5).

| Case | Measure | Thresholds by held-out week | Settled | Share | Right | Wrong | Unscored | Precision | Bar |
|---|---|---|---|---|---|---|---|---|---|
| `batch` | Jaccard | 0.39, none, none, none | 3 | 0.4% | 2 | 1 | 0 | 0.667 | fails |
| `batch` | MiniLM | 0.90, 0.90, 0.88, 0.90 | 20 | 2.8% | 11 | 1 | 8 | 0.917 | fails |
| `batch` | bge-small | 0.94, 0.95, 0.95, 0.95 | 12 | 1.7% | 6 | 1 | 5 | 0.857 | fails |
| `event` | Jaccard | none, none, none, none | 0 | 0.0% | 0 | 0 | 0 | — | fails |
| `event` | MiniLM | 0.90, 0.90, 0.89, none | 1 | 0.1% | 0 | 1 | 0 | 0.000 | fails |
| `event` | bge-small | 0.93, 0.92, 0.93, none | 1 | 0.1% | 0 | 1 | 0 | 0.000 | fails |

"None" is a fold where no threshold holds 0.95 on the other three weeks; it settles nothing.

## Pairs at the frozen threshold

The frozen threshold is the same pick over all four weeks. Pair precision and recall are of
"same true event" over every pair the case could match: two stories of one batch (1,304 pairs,
245 in one event), or a story and an earlier story in one of its film's events at most 14 days
older (3,499 pairs, 84 in one event). A pair where neither story should publish counts as not
the same event, which is why pair precision sits under the settled stories' precision.

| Case | Measure | Frozen threshold | Pairs matched | Pair precision | Pair recall | Settled (all weeks) | Right | Wrong | Unscored |
|---|---|---|---|---|---|---|---|---|---|
| `batch` | Jaccard | none | — | — | — | — | — | — | — |
| `batch` | MiniLM | 0.90 | 16 | 0.625 | 0.041 | 15 (2.1%) | 9 | 0 | 6 |
| `batch` | bge-small | 0.95 | 10 | 0.500 | 0.020 | 9 (1.3%) | 5 | 0 | 4 |
| `event` | Jaccard | none | — | — | — | — | — | — | — |
| `event` | MiniLM | 0.90 | 3 | 1.000 | 0.036 | 2 (0.3%) | 2 | 0 | 0 |
| `event` | bge-small | 0.93 | 1 | 1.000 | 0.012 | 1 (0.1%) | 1 | 0 | 0 |

No threshold holds 0.95 on Jaccard over the four weeks: its best is 0.833, at 0.40, settling 7
stories. Its pairs there, for comparison: on `batch`, 7 matched, pair precision 0.714 and recall
0.020; on `event`, 2 matched, both wrong.

## The curve, for context

All four weeks at once, so in sample: what each threshold would settle, and how. It decides
nothing. The Jaccard rows reproduce the spec's throwaway estimate exactly.

| Case | Measure | Threshold | Settled | Share | Precision | Wrong: mixed | Wrong: different event |
|---|---|---|---|---|---|---|---|
| `batch` | Jaccard | 0.15 | 156 | 22.1% | 0.762 | 19 | 6 |
| `batch` | Jaccard | 0.20 | 92 | 13.0% | 0.788 | 13 | 1 |
| `batch` | Jaccard | 0.25 | 46 | 6.5% | 0.824 | 5 | 1 |
| `batch` | MiniLM | 0.70 | 156 | 22.1% | 0.853 | 13 | 2 |
| `batch` | MiniLM | 0.75 | 124 | 17.6% | 0.901 | 8 | 0 |
| `batch` | MiniLM | 0.80 | 91 | 12.9% | 0.887 | 7 | 0 |
| `batch` | MiniLM | 0.85 | 47 | 6.7% | 0.788 | 7 | 0 |
| `batch` | bge-small | 0.80 | 163 | 23.1% | 0.829 | 18 | 1 |
| `batch` | bge-small | 0.85 | 118 | 16.7% | 0.890 | 8 | 1 |
| `batch` | bge-small | 0.90 | 56 | 7.9% | 0.930 | 3 | 0 |
| `event` | Jaccard | 0.20 | 56 | 7.9% | 0.196 | 26 | 19 |
| `event` | MiniLM | 0.70 | 95 | 13.5% | 0.126 | 59 | 24 |
| `event` | MiniLM | 0.80 | 22 | 3.1% | 0.182 | 13 | 5 |
| `event` | bge-small | 0.80 | 105 | 14.9% | 0.143 | 56 | 34 |
| `event` | bge-small | 0.85 | 32 | 4.5% | 0.313 | 17 | 5 |

- **On `batch`, the embeddings beat Jaccard** but not by enough. bge-small comes closest to the bar,
  0.930 at 7.9%; where either embedding settles more than 10%, its best precision is 0.901
  (MiniLM at 0.75, 17.6%).
- **Mixed pairs are most of every error column.** The few different-event errors on `batch` are
  same-day stories of one film that report different developments in near-identical phrasing,
  two castings on one film for instance.
- **Precision falls as well as rises with the threshold** (MiniLM `batch`: 0.901 at 0.75, 0.788
  at 0.85). The stories that are closest in wording include reaction pieces built on the scoop's
  headline, so tightening the match does not remove them.

## The errors

No case and measure has a wrong settled story at its frozen threshold, which is the lowest one
holding 0.95 over all four weeks. The errors that decided the bar are the out-of-week ones,
where a threshold picked on three weeks met the fourth. One per case and measure that made any:

| Case | Measure | Kind | Similarity | Days apart | The story, and the one it followed |
|---|---|---|---|---|---|
| `batch` | Jaccard | different event | 0.50 | 0 | Two castings on Searchlight's *Playmates*, one actor each, in the same wording |
| `batch` | MiniLM | mixed | 0.89 | 0 | Two reports of Marvel's planned Patrick Stewart tribute in *Avengers: Doomsday*, one labelled news and one not |
| `batch` | bge-small | mixed | 0.94 | 0 | Two stories on *Avengers: Doomsday*'s ten credited writers, one of them news and one not |
| `event` | MiniLM | mixed | 0.89 | 10 | A piece on the Scarlet Witch's return in *Avengers: Doomsday*, matched to an earlier story in the film's events on the same return |
| `event` | bge-small | mixed | 0.92 | 3 | "Why Robert Pattinson is perfect" for the next Bond, matched to the casting announcement |

The last is the spec's own example of a mixed pair, found again by an encoder: the reaction
repeats the news's key phrase, which is exactly what a similarity measure rewards.

## Release dates (D-3045.1)

No extractor was built. The counts:

- **The saved replay** of `identity>cluster-news` over 2026-11-30 to 2026-12-07
  (`replays/3039/identity_cluster-news/replies.jsonl`): 2 of 92 cluster replies' groups are
  typed `release_date`, holding 4 stories; one story was rejected `release-date-unchanged`.
- **Production,** in the local copy (last ingest run 2026-12-14 18:00 UTC): 44 stories rejected
  on a `release-date-*` note in all its history (26 `unchanged`, 17 `restated`, 1
  `uncorroborated`), 6 of them fetched in the four training weeks, all `unchanged`. The spec
  counted 42 before the copy was refreshed.

## What this leaves

- **The cluster call's cost is in extraction, not in repeats.** The spec estimated the mentions
  and organisations lists at about 61% of the call, and a perfect near-duplicate step at about
  15% of it. NEU-3056 is the ticket for the extraction; nothing here changes its case.
- **A story-type signal would change the picture.** The mixed pairs are what sink both cases:
  were reaction pieces taken out first, the same-day news-only pairs the spec measured at 0.96
  to 0.99 would be what remains. NEU-3046's story-type classifier is that signal; this spike's
  tooling can be re-run on its output, as a new spike with its own bar.

## Commands

From the main checkout, where `spike-data/` lives:

```bash
task ml:run -- embed --encoder minilm --rows spike-data/training.jsonl \
    --out spike-data/dupes/training.minilm.vectors.jsonl
task ml:run -- embed --encoder bge-small --rows spike-data/training.jsonl \
    --out spike-data/dupes/training.bge-small.vectors.jsonl
task shell
python scripts/spike_dupes.py measure --rows spike-data/training.jsonl \
    --labels spike-data/training.labels.3039.jsonl \
    --events spike-data/training.events.3039.jsonl \
    --news-scores spike-data/ml/news.scores.jsonl \
    --vectors minilm=spike-data/dupes/training.minilm.vectors.jsonl \
    --vectors bge-small=spike-data/dupes/training.bge-small.vectors.jsonl \
    --out spike-data/dupes/measure.json --settings-out spike-data/dupes/settings.json
```

`measure` prints the report and writes it to `--out`. With no case passing it writes no
settings file and says so. It takes a few seconds; each embedding run takes minutes on CPU.

The release-date counts are a read of the replay's replies (`events[].type == "release_date"`)
and of `news.story.link_note LIKE 'release-date-%'`.

## Approximations

NEU-3031's and the spec's apply. These are added:

- **The `event` case compares with true events,** made of the population's should-publish
  stories from earlier days, so its reference set is perfect. A run's published events hold
  wrong stories too, which could only make it worse.
- **An `event` story can follow one that `event` itself settled.** The reference set is every
  true-event story from earlier days, including ones that matched an even earlier story.
  Production would do the same, since a settled story joins its event, so D-3045.4's
  no-chaining rule is read as applying within a batch. At the thresholds the folds picked,
  `event` settled at most one story a fold.
- **Days, not hours.** A batch is one film and one `day`, and "at most 14 days older" is read in
  days.
- **The out-of-week folds are small.** A week holds 141 to 206 stories, and a fold's precision
  turns on one or two settled stories. The pooled figures are well under the bar either way.

## Spend

| Item | Cost |
|---|---|
| Model calls | $0.00 |
| This ticket's cap (D-3045.10) | $6.00 |
