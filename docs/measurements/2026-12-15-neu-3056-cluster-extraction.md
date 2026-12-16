# Cheaper person and organisation extraction in the cluster call — 2026-12-15

> NEU-3056, spec `docs/specs/NEU-3056-cheaper-cluster-extraction.md` (committed before the runs).
> Builds on `2026-12-14-neu-3039-taggers-and-people.md` (the replay and its inputs) and
> `2026-12-12-neu-3012-claude-benchmark.md` (the casting test's Opus figures). Everything is
> measured on the training week 2026-11-30 to 2026-12-07. No hold-out story was read: no command
> below passes the hold-out flag, and every `summary.json` records `hold_out: false`.
>
> - **Date:** 2026-12-15, in the dev containers, against the local copy of production. No
>   `task db:refresh` during this ticket.
> - **Arrangement:** `identity>cluster-news` (control), the shipped one, against two arms that
>   change only its cluster step. Link verdicts come from the shared link cache, so every run
>   links the same stories; cluster replies are never shared (`--rep` keys the cluster cache).
> - **Models:** cluster on Opus 5.5 (`claude-opus-5-5`), effort unset, as production. `split`'s
>   extraction call on Haiku 5.5 (`claude-haiku-5-5`), effort unset.
> - **Prompts frozen first:** the arms' edits were committed in f734a4c, after the 2026-11-29
>   parse check and before the first run. No prompt changed after it.
> - **These are model labels.** True events are Sonnet 5.5's (NEU-3039's labels), and the name
>   scores read control's own Opus output as the reference.

## Outcome

- **`skip` is a yes.** Telling the cluster call to list no people or organisations for a story it
  puts in an `off_topic` group cuts the cluster cost by **16.1%** ($1.80 a week against $2.14).
  It finds more true events than control (46.3 against 44.3) at a higher event F1 (0.7165 against
  0.7056), passes all four name scores against the floor, and passes the casting test at **36 of
  37** later signings and **19 of 24** continuations (bar 31 and 16), the same as Opus on the
  production prompt in NEU-3012.
- **`split` is a no.** Grouping on Opus and extracting on Haiku 5.5 cuts the cost by 56.3%, but it
  fails the ship rule on event F1 (0.6818 against a limit of 0.6906) and the names bar on
  organisations (0.8841 against 0.8965) and casting (0.8086 against 0.8230). It did not go to the
  casting test.
- **Recommendation: ship `skip`.** Projected monthly cost of the link pipeline's model calls falls
  from **$15.43 to $12.97**. Follow-up: **NEU-3058** (*Ship the cluster prompt's off-topic skip*),
  blocked by NEU-3048.
- Spend: **$17.44** of the $25 cap.

| | Control | `skip` | `split` |
|---|---|---|---|
| Events found (of 69), mean | 44.33 | **46.33** ✓ | 44.00 ✓ |
| Event F1, mean | 0.7056 | **0.7165** ✓ | 0.6818 ✗ |
| Uncached cluster cost per run, mean | $2.1422 | **$1.7965** ✓ | $0.9352 ✓ |
| Saving | — | 16.14% | 56.34% |
| Names bar (D-3056.6) | floor | pass | fail: organisations, casting |
| Ship rule (D-3056.7) | — | pass | fail: F1 |
| Casting test (D-3056.8) | 36 / 19–20 (NEU-3012) | **36 / 19** pass | not run |
| Projected month | $15.43 | **$12.97** | $6.84 |

Limits, from control's unrounded averages: found ≥ 43.33, F1 ≥ 0.6906, cost ≤ $1.9280.

## Where the control's cluster cost goes (D-3056.3)

Mean over the three control runs, uncached. Thinking is the API's own count (`thinking_tokens`
on every call, none unknown), priced at the output rate. The visible reply's output tokens are
divided between groups and extraction **by characters**: the API does not count them apart.
"Kept" is a story the reply put in any group but `off_topic`; "dropped" is one in an `off_topic`
group.

| Part | $ per run | Share |
|---|---|---|
| Input (prompt and stories, cache reads included) | 0.4980 | 23.25% |
| Thinking | 0.4853 | 22.66% |
| Visible reply: groups | 0.1743 | 8.14% |
| Visible reply: extraction for kept stories | 0.6592 | 30.77% |
| Visible reply: extraction for dropped stories | 0.3253 | 15.18% |
| **Cluster call** | **2.1422** | 100% |

The extraction is 46% of the call; the dropped stories' share (15.2%) is output paid for and
never stored, since `apply_cluster_decisions` records names only for clustered stories.

The same split for the arms, mean per run:

| Part | Control | `skip` | `split` grouping (Opus) | `split` extraction (Haiku) |
|---|---|---|---|---|
| Input | 0.4980 | 0.5123 | 0.4789 | 0.0084 |
| Thinking | 0.4853 | 0.4233 | 0.2361 | 0.0202 |
| Groups | 0.1743 | 0.1778 | 0.1742 | — |
| Extraction, kept | 0.6592 | 0.6831 | — | 0.0171 |
| Extraction, dropped | 0.3253 | 0.0000 | — | — |
| Unparsed reply | — | — | — | 0.0002 |
| **Total** | **2.1422** | **1.7965** | **0.8892** | **0.0459** |

`skip`'s saving is the dropped extraction (all of it) and 13% of the thinking; its kept extraction
grew because it kept more stories (below). `skip`'s input rose by the one added sentence.

## Each run (D-3056.5)

Event scores against NEU-3039's 69 true events. "Kept" is stories the replay clustered;
"off-topic" the cluster call's own rejections. The other drops (stale stage, unchanged release
date) are the create branch's, between 14 and 16 in every run.

| Run | Published | Found | P | R | F1 | Kept | Off-topic | Cluster calls | Extract calls | Films failed | Cluster $ | Extract $ |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| control 1 | 56 | 44 | 0.7857 | 0.6377 | 0.7040 | 95 | 90 | 92 | — | 0 | 2.1239 | — |
| control 2 | 59 | 45 | 0.7627 | 0.6522 | 0.7031 | 98 | 87 | 92 | — | 0 | 2.1391 | — |
| control 3 | 55 | 44 | 0.8000 | 0.6377 | 0.7097 | 92 | 93 | 92 | — | 0 | 2.1635 | — |
| `skip` 1 | 59 | 46 | 0.7797 | 0.6667 | 0.7188 | 96 | 90 | 92 | — | 0 | 1.7757 | — |
| `skip` 2 | 60 | 46 | 0.7667 | 0.6667 | 0.7132 | 109 | 76 | 92 | — | 0 | 1.8342 | — |
| `skip` 3 | 62 | 47 | 0.7581 | 0.6812 | 0.7176 | 101 | 84 | 92 | — | 0 | 1.7796 | — |
| `split` 1 | 63 | 46 | 0.7302 | 0.6667 | 0.6970 | 106 | 80 | 93 | 65 | 1 | 0.8957 | 0.0476 |
| `split` 2 | 56 | 41 | 0.7321 | 0.5942 | 0.6560 | 94 | 90 | 92 | 62 | 0 | 0.8807 | 0.0431 |
| `split` 3 | 61 | 45 | 0.7377 | 0.6522 | 0.6923 | 108 | 77 | 92 | 64 | 0 | 0.8913 | 0.0471 |

- **Parse failures:** none in any cluster call. One `split` extraction reply (run 1, 2026-12-05)
  was malformed JSON, a key with no colon after it; the film's stories stayed unclustered that
  day and were clustered on the next, which is the 93rd cluster call. `split` made no extraction
  call for 28, 30 and 28 films whose grouping kept no story.
- **Averages beside control:**

| | Found | P | R | F1 | Cluster $ (with extraction) |
|---|---|---|---|---|---|
| Control | 44.33 | 0.7828 | 0.6425 | 0.7056 | 2.1422 |
| `skip` | 46.33 | 0.7682 | 0.6715 | 0.7165 | 1.7965 |
| `split` | 44.00 | 0.7333 | 0.6377 | 0.6818 | 0.9352 |

`skip` trades a little precision for more recall, and calls fewer stories off-topic (83.3 a run
against control's 90.0). Its run 2 kept 109 stories, the most of any run. Three runs do not say
whether that is the instruction or the call's own variation: control's off-topic count ranges 87
to 93, `skip`'s 76 to 90.

## Thinking in the grouping call (D-3056.3)

Thinking tokens per run, summed over the week's cluster calls:

| | Run 1 | Run 2 | Run 3 | Mean | Against control |
|---|---|---|---|---|---|
| Control | 24,240 | 24,406 | 24,154 | 24,267 | — |
| `skip` | 20,734 | 21,814 | 20,941 | 21,163 | −12.8% |
| `split` grouping (Opus) | 12,030 | 11,431 | 11,954 | 11,805 | −51.4% |
| `split` extraction (Haiku) | 41,997 | 37,799 | 41,621 | 40,472 | — |

The shorter grouping task thinks half as much. Haiku thinks more than Opus did over the whole
call, but at a fortieth of the output rate ($0.50 against $20 a million tokens).

## Names (D-3056.6)

Four F1 scores over the stories both runs clustered on the same film. The floor is control's mean
over its three pairs (1–2, 1–3, 2–3); an arm's score is the mean over its nine pairs with control.
An arm passes when each score is at least the floor less 0.05.

| Score | Floor | Limit | `skip` | `split` |
|---|---|---|---|---|
| People | 0.9925 | 0.9425 | 0.9950 ✓ | 0.9724 ✓ |
| Organisations | 0.9465 | 0.8965 | 0.9444 ✓ | 0.8841 ✗ |
| Casting | 0.8730 | 0.8230 | 0.8922 ✓ | 0.8086 ✗ |
| Joining | 0.9346 | 0.8846 | 0.9346 ✓ | 0.9119 ✓ |

**Reported only, not judged.** Field agreement over people both runs stored, mean over pairs;
`evidence_in_story` is the share of a run's stored names whose quoted span is in the story text.

| | Role | Department | Title mentioned | Evidence in story (runs 1–3) |
|---|---|---|---|---|
| Control (3 pairs) | 0.968 | 0.997 | 0.968 | 0.835, 0.858, 0.812 |
| `skip` (9 pairs) | 0.956 | 0.994 | 0.974 | 0.847, 0.843, 0.858 |
| `split` (9 pairs) | 0.883 | 0.896 | 0.938 | 0.864, 0.897, 0.870 |

Stored names per run (people / companies / franchises): control 207/66/18, 213/67/16, 199/70/18;
`skip` 204/71/20, 225/72/21, 214/71/17; `split` 218/68/9, 200/62/9, 223/70/8. **Haiku lists about
half as many franchises,** which is most of `split`'s organisations shortfall.

**Organisation beat differences** (an organisation whose event type differs from control's in
any run):

- `skip`, 10 rows, all one announcement: the Wicker directors' *The Repossession* (Black Bear,
  Pinky Promise, Working Title) across six outlets. Control filed it as `announced` in all
  three runs; `skip` as `company_attached` in two and `announced` in one. This is the group's type
  and not the extraction: the beat comes from the group the story sits in.
- `split`, 22 rows, every one toward `company_attached` (or a missing name), across fifteen
  organisations; among them Apple TV filed as `company_attached` where control had `casting`.

## Casting test (D-3056.8)

Run once for `skip`, the only arm to pass both the names bar and the ship rule: NEU-2741's 95
labelled decisions, wording `new` (the `skip` edit of `_INSTRUCTIONS`), Opus 5.5, scored with
the joining re-route. The comparator is NEU-3012's Opus runs on production's `_INSTRUCTIONS`.

| | Later signings → new casting (of 37) | Continuations attached (of 24) | `parse_ok` | Cost |
|---|---|---|---|---|
| **`skip`** | **36** | **19** | 1.000 | $2.4412 |
| Opus, production prompt (NEU-3012, 3 runs) | 36, 36, 36 | 19, 19, 20 | 1.000 | $2.34–2.49 |
| Bar | 31 | 16 | 0.989 | — |

`skip`'s one later-signing miss is *Lincoln in the Bardo* 2026-09-04, kept on a stale event. Its
continuation misses are three new `other` groups, one new `company_attached`, and *Boutique*
2026-11-12, re-routed by Paul Giamatti. Opus formed 36 new casting events itself
(`model-new-casting`), as in NEU-3012, so the re-routed counts are 0, 1 and 0.

**Payload check (free):** today's export has 119 payloads, NEU-3012's had 118; `--labelled-only`
keeps the same 95. Rescoring NEU-2778's committed replies on today's payloads gave 34, 32 and 32
of 37 and 18, 19 and 18 of 24, with 31, 31 and 32 later signings and 19, 21 and 23 new events
re-routed: NEU-3012's recorded figures.

## Projected monthly cost

$15.25 × (arm's uncached cluster cost ÷ control's) + $0.18 for the other stages:

| | Ratio | Month |
|---|---|---|
| Control | 1.000 | $15.43 |
| `skip` | 0.8386 | $12.97 |
| `split` | 0.4366 | $6.84 |

## Spend (D-3056.10)

From each `summary.json`'s `cost_usd` (every call live: `cached_calls` is empty in all of them)
and the casting run's printed cost.

| Item | $ |
|---|---|
| Parse check, 2026-11-29: `skip` (cluster 0.2192, link 0.0045) | 0.2237 |
| Parse check, 2026-11-29: `split` (cluster 0.1444, extract 0.0046) | 0.1490 |
| Control, runs 1–3 (run 1 includes $0.0011 of link calls) | 6.4276 |
| `skip`, runs 1–3 | 5.3895 |
| `split`, runs 1–3 (cluster and extract) | 2.8055 |
| Casting test, `skip` | 2.4412 |
| Payload check (rescoring saved replies) | 0.0000 |
| **Total** | **17.4365** |

Under the $25 cap; no raise was needed.

## Files

Beside this doc:

- `2026-12-15-neu-3056-runs/<run>/`: each run's `summary.json`, `events.jsonl.gz` and
  `mentions.jsonl.gz`. `mentions.jsonl` holds no `evidence_span`; the span check is kept as
  `evidence_in_story`, a yes or no per row. `replies.jsonl` and `stories.jsonl` quote stories and
  stay under the gitignored `replays/3056/`.
- `2026-12-15-neu-3056-casting-skip-replies.jsonl.gz`, `-casting-skip.csv` and
  `-casting-skip-reroute.csv`: the casting test's replies and both scorers' rows, as NEU-2778 and
  NEU-3012 committed theirs.

## Commands

```bash
# Inputs copied into the worktree's gitignored spike-data/ and replays/cache/ from the main checkout.

# Parse check, 2026-11-29, each arm once (before the freeze commit)
docker compose exec -T upmovies-backend python scripts/replay_arrangement.py \
  --arrangement 'identity>cluster-news-skip' --from 2026-11-29 --to 2026-11-30 \
  --out replays/3056/parse-check-skip --spans spike-data/training.tags-best.jsonl \
  --news-scores spike-data/ml/news.scores.jsonl --ranks spike-data/rank/people.ranks.jsonl
# (and the same with identity>cluster-news-split, --out replays/3056/parse-check-split)

# The nine runs: replays/3056/run-rep.sh <rep> for rep 1, 2, 3 runs each arrangement in turn:
docker compose exec -T upmovies-backend python scripts/replay_arrangement.py --arrangement "$a" \
  --rep "$rep" --from 2026-11-30 --to 2026-12-07 --out "replays/3056/runs/${d}_rep${rep}" \
  --spans spike-data/training.tags-best.jsonl --news-scores spike-data/ml/news.scores.jsonl \
  --ranks spike-data/rank/people.ranks.jsonl
# for a in identity>cluster-news, identity>cluster-news-skip, identity>cluster-news-split; d is a with > as _

# Scores, verdicts, cost split (reproduces from the committed runs directory too)
docker compose exec -T upmovies-backend python scripts/spike_score.py extraction \
  --runs docs/measurements/2026-12-15-neu-3056-runs --rows spike-data/training.jsonl \
  --labels spike-data/training.labels.3039.jsonl --events spike-data/training.events.3039.jsonl

# Casting test payloads
docker exec -i tbc_postgresql_db psql -U root -d upmovies -q \
  < docs/measurements/2026-12-03-neu-2741-queries.sql | grep '^{' > replays/3056/payloads.jsonl

# Payload check: NEU-2778's saved replies on today's payloads
docker compose exec -T upmovies-backend sh -c 'python scripts/score_cluster_casting_reroute.py \
  --replies docs/measurements/2026-12-03-neu-2778-replies.jsonl.gz --wording new --joining \
  --stage docs/measurements/2026-12-03-neu-2778-film-stage.jsonl \
  --cast docs/measurements/2026-12-03-neu-2744-decision-cast.jsonl --labelled-only \
  --out replays/3056/payload-check.csv < replays/3056/payloads.jsonl'

# Casting test, skip
docker compose exec -T upmovies-backend sh -c 'python scripts/replay_cluster_casting_rule.py \
  --arm skip --wordings new --labelled-only --provider anthropic --model claude-opus-5-5 \
  --raw replays/3056/casting-skip-replies.jsonl.gz --out replays/3056/casting-skip.csv \
  < replays/3056/payloads.jsonl'
docker compose exec -T upmovies-backend sh -c 'python scripts/score_cluster_casting_reroute.py \
  --replies docs/measurements/2026-12-15-neu-3056-casting-skip-replies.jsonl.gz --wording new \
  --joining --stage docs/measurements/2026-12-03-neu-2778-film-stage.jsonl \
  --cast docs/measurements/2026-12-03-neu-2744-decision-cast.jsonl --labelled-only \
  --out replays/3056/casting-skip-reroute.csv < replays/3056/payloads.jsonl'
```

## Approximations

NEU-3031's replay approximations and the spec's own apply: the reference for names is a model
(control's Opus output), the true events are Sonnet 5.5's labels, the week is small (69 true
events; one joiner is worth about 0.02), the bar was set with Sonnet's figures in view, the
casting test uses `_INSTRUCTIONS` and not the cluster-news prompt production mostly sends, and
link verdicts are shared, so the runs show the cluster call's variation and not the pipeline's.
Added here:

- **The visible reply is split by characters,** groups against extraction, within each call. The
  thinking share is exact.
- **The casting test ran once,** against NEU-3012's three Opus runs. One run at 36 and 19 matches
  their 36 and 19–20, with five and three decisions of headroom.
- **One `split` extraction reply was malformed,** and its film retried the next day. The prompts
  were frozen, so it is reported rather than fixed; it counts against `split` only through that
  day's missing events.
- **`skip`'s organisation differences are one announcement's beat,** repeated across seven
  outlets, so ten rows are one disagreement.
- **The tests do not check at the database** that a failed `split` extraction leaves the film's
  stories unclustered. The replay applies groups only after both replies parse, which the unit
  test of the merge covers; run 1's failed film shows it held.
