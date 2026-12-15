# NEU-3040 — Spike: link and cluster stories hourly instead of once a day

**Ticket:** NEU-3040 · **Blocked by:** NEU-3038 (done) ·
**Related:** NEU-3047 (shipped the arrangement this measures), NEU-3048 (its seven-night
validation), NEU-3045 and NEU-3046 (the other two spikes) ·
**Builds on:** `NEU-3031-end-to-end-split-spike.md` (the harness and the event score),
`NEU-3039-more-taggers-and-tmdb-people-signals.md` (rewound credits, revised labels) ·
**ADRs:** `../adr/0013-entity-scoped-enumeration-over-the-changes-feed.md` (the sweep runs before the daily
job), `../adr/0035-a-classifier-rejects-the-model-judges-identity-the-cluster-call-judges-news.md`
(`identity>cluster-news`)

Written by `/personal:planit NEU-3040` on 2026-12-15, from an interview with Tom, before any
cadence was replayed. Where it and the ticket differ, this file governs.

## Problem

Stories are fetched every hour, but link, cluster and summarize run only in the daily job at
09:00 UTC. A story waits a median of 13.1 hours and a 90th percentile of 20.0 hours from fetch
to link verdict (the ticket's measurement, 2026-11-09 to 2026-12-07). Nobody has measured what
running those stages hourly would cost, or what it would do to the events published.

## Facts checked on 2026-12-15

From the local copy of production (last story fetched 2026-12-14 18:00 UTC), the saved spike
data and the code.

- **Films often arrive after their story.** Of the 405 should-publish training stories, 96
  (24%) were fetched before their film was in the catalog. In all 96 the film was added before
  production's daily link run judged the story.

  | Week of | Should publish | Film added after the fetch |
  |---|---|---|
  | 2026-11-09 | 120 | 48 |
  | 2026-11-16 | 91 | 20 |
  | 2026-11-23 | 79 | 13 |
  | 2026-11-30 | 115 | 15 |

- **A link rejection is final.** The link stage selects `pending` stories only, so a story
  judged before its film arrived is never judged again.
- **Cluster calls should rise by about a third, not several times.** In NEU-3039's
  `identity>cluster-news` replay of 2026-11-30 to 2026-12-07, the 96 stories that ended linked
  span 70 film-hours and 52 film-days, a ratio of 1.35. The replay made 92 cluster calls,
  because films whose stories the cluster call then rejected are clustered too. The ratio is an
  estimate for that week and is what this spike measures properly.
- **Nothing is published without a summary.** Public reads join `news.event_summary` inner, so
  linking sooner while clustering daily reaches readers no sooner.
- **A summary is written once.** `_select_pending` (`src/upmovies/synthesize/pipeline.py`)
  takes events with no summary (or a superseded deterministic one), from the stories the event
  holds then. Later stories do not refresh it.
- **The arrangement projects at $15.43 a month:** link $0.11, cluster $15.25, summarize $0.07
  (`docs/measurements/2026-12-14-neu-3038-end-to-end.md`).
- **Run noise is about 0.03.** The arrangement's three hold-out runs scored event F1 0.735 to
  0.761.
- **Labels and scores cover all four training weeks.** 7,026 stories, 405 should-publish, 269
  labelled events. `ml/news.scores.jsonl` and `rank/people.ranks.jsonl` hold an out-of-fold
  score and a full ranking for every one of the 7,026.
- **The harness has no step size.** `scripts/replay_arrangement.py` walks one UTC day at a time
  and puts a story on the day production judged it.
- **Two per-run health checks need 50 stories** (`LINK_CLASSIFIER_HEALTH_MIN_STORIES`,
  `LINK_RETRIEVAL_HEALTH_MIN_STORIES`). An hour brings about 10.

## Vocabulary

Used in this file and the measurement doc only. `CONTEXT.md` does not change: nothing ships.

- **Cadence**: when the link stage and the cluster stage run. One of the four in D-3040.1.
- **Step**: one simulated run in a replay.
- **Late film**: a story's film that entered the catalog after the story was fetched.
- **Recheck**: putting a story the link call rejected back to the link call, because its
  candidates have since gained a film.

## Decisions

**D-3040.1 — Four cadences.** All replay `identity>cluster-news` unchanged.

| Cadence | Link | Cluster | Window |
|---|---|---|---|
| `daily` | once a day, as production | once a day | four weeks, and the last week alone |
| `hourly-recheck` | every hour, with a daily recheck | every hour | four weeks |
| `hourly` | every hour | every hour | last week |
| `link-hourly` | every hour | once a day | last week |

Four weeks is 2026-11-09 to 2026-12-07. The last week is 2026-11-30 to 2026-12-07.

`hourly` and `link-hourly` get one week because both lose late-film stories with no way back,
and `link-hourly` publishes no sooner than `daily`. They are run to show the size of that loss.

Rejected: three runs of one week. It measures run noise directly, but on 69 true events, for a
similar cost. Rejected: all four cadences over four weeks, about $16 more on two likely
failures.

**D-3040.2 — The recheck.** It runs in the daily step only, before that step's new stories are
linked. A story is rechecked when all of these hold:

1. the link call rejected it, or it was rejected for having no candidates;
2. it is still inside the arrangement's recency window;
3. its offered candidates (the ranker's top 2, read at this step) include a film that entered
   the catalog after the story's last verdict.

A classifier rejection is never rechecked: the classifier does not read the film. Neither is a
story the cluster stage rejected, or one linked to the wrong film. The doc counts that last
group, since the recheck cannot recover it.

Rejected: rechecking every rejected story daily. It would ask the same question again for
stories whose candidates did not change. Rejected: holding every unmatched story as pending
until the daily run, which gives the same answer but needs a new state to describe.

**D-3040.3 — The switch rule, fixed before any run.** Compare each cadence with `daily` over
the same window. A cadence **qualifies** when all four hold:

1. its event F1 is no more than 0.03 below `daily`'s;
2. its event recall is no more than 0.03 below `daily`'s;
3. its projected cost is at most $30 a month, all providers and stages;
4. its median fetch-to-publish latency is at most 2 hours.

Decide on unrounded scores, pooled over the window (one score over all its events, not a mean
of weeks). If both `hourly` and `hourly-recheck` qualify, the one with the higher event recall
on the last week wins, and a tie goes to `hourly`, which is simpler to ship. If none
qualifies, the doc says to keep the daily cadence.

Rejected: a 0.01 tolerance, which run noise alone could fail. Rejected: reporting with no rule.

**D-3040.4 — Training weeks only.** The hold-out is not read, including its committed rulings.
An hourly cadence can publish stories outside the ruled pool, which those rulings cannot score.
The labels here are Sonnet 5.5's, so a score compares cadences and is not an accuracy claim.

**D-3040.5 — Pre-model steps read the saved out-of-fold scores,** not the inference service.
The shipped classifier and ranker were fitted on these weeks, so the service would be scoring
its own training data. A story's ranking is first cut to the films offered at that step, and
then to the top 2. `offered_set` cuts first today, which would leave a story one film short
whenever a top-2 film is late.

**D-3040.6 — Summaries are counted, not replayed.** The doc reports the share of published
events that gain a story at a later step than the one that created them, for `daily` and
`hourly-recheck`. Those are the events whose summary would miss a story. Whether to refresh
summaries is the shipping ticket's decision.

**D-3040.7 — Spend is capped at $35** for this ticket, apart from NEU-3031's $120. See
[Spend](#spend).

**D-3040.8 — Nothing under `src/upmovies/` or `orchestration/` changes.** The work is in
`scripts/` and its tests, plus the measurement doc.

## The harness

`scripts/replay_arrangement.py` gains `--cadence {daily,hourly,hourly-recheck,link-hourly}`,
default `daily`. With `daily`, behaviour and cache keys are as they are now.

- **Steps.** An hourly cadence has one step per UTC hour. A step's instant is when production's
  `feeds` run for that hour finished (`ingest.ingest_run`), or five minutes past the hour if
  there is none. The daily step's instant is production's link start that day
  (`run_starts`), as now. The 09:00 hour's step is the daily step.
- **Stories.** At a step, the link stage judges pending stories fetched by the step's instant
  and inside the recency window. `replay_days` keeps placing stories for `daily`.
- **The catalog at a step.** The candidate index leaves out films created after the step's
  instant, and credits are rewound to that instant. `without_films_ingested_after`,
  `build_candidate_index(history_at=)` and `with_credits_rewound` already take one. An index
  build takes about 2 seconds, so 672 hourly steps add about 25 minutes a replay. Reusing an
  index between steps where no film or credit changed is the implementer's choice.
- **Dates in prompts** stay the step's UTC day.
- **What each step publishes is recorded.** Row timestamps in the scratch copy are wall-clock
  time, so after each cluster pass the harness records the step instant for every new event
  and every story newly in an event. `events.jsonl` gains the creating step and each story's
  step.
- **`summary.json` gains** the cadence, the number of steps, cluster calls, rechecked stories,
  and rechecked stories that linked.
- **The scratch database and default output folder are named by arrangement and cadence,** so
  two cadences cannot overwrite each other.
- **A missing ranking.** If a story reaches the ranker with no saved ranking, or an offered
  film is not in it, the film keeps its retrieval order after the ranked ones. The summary
  counts these.

`scripts/spike_score.py` gains a `cadence` subcommand. It takes a cadence's run, the `daily`
run over the same window, the labels and the events, and prints every figure the doc needs.

## What is reported

For each cadence and window:

- **Event precision, recall and F1**, pooled, and for the four-week runs by week as well.
- **Projected monthly cost by stage.** Each stage's $15.43-projection figure, times the
  cadence's uncached cost for that stage over `daily`'s on the same window. Summarize scales
  with events published. `today` is not replayed, so `projection()` is not reused as it is.
- **Cluster calls**, against `daily`'s.
- **Fetch-to-publish latency**, median and 90th percentile. Per published event created in the
  window: from its earliest story's fetch to the step that created it, plus 5.5 minutes,
  production's mean link and synthesize run time. An hourly run has fewer stories and should
  be shorter, so this overstates the hourly cadences' latency if anything.
- **Late films:** should-publish stories judged before their film was in the catalog; of
  those, how many were rejected, linked to another film, recovered by the recheck, or lost.
- **Summaries:** the share from D-3040.6.

## Runs

Do not run `task db:refresh` between the first run and the last: every cadence must read the
same catalog. The saved inputs are in the main checkout's gitignored `spike-data/`, not in a
worktree, so run from the main checkout or copy them in. The reply cache stays on, so two
cadences that ask the same question share one answer. Costs are projected from uncached spend.

1. `daily`, `hourly`, `link-hourly` and `hourly-recheck` over one day, 2026-11-30, as a smoke
   test.
2. `daily`, `hourly` and `link-hourly` over the last week.
3. `daily` over four weeks.
4. `hourly-recheck` over four weeks.

To compare `hourly` with `hourly-recheck`, read `hourly-recheck`'s last week out of its
four-week run. It starts that week with three weeks of replayed events behind it, where
`hourly` starts from production's. The doc lists that as an approximation.

A run that fails for a reason outside the cadence (a provider error, a billing failure) is
repeated and the doc says so.

## Spend

| Run | Estimate |
|---|---|
| Smoke test | about $1.50 |
| `daily`, last week | up to $2.30, mostly cached |
| `hourly`, last week | about $3.10 |
| `link-hourly`, last week | about $2.30 |
| `daily`, four weeks | about $9.10 |
| `hourly-recheck`, four weeks | about $12.40 |
| **Total** | **about $31, capped at $35** |

Scaled from NEU-3039's uncached $2.27 for one daily week and the 1.35 ratio above. Not
measured. Before step 4, project its cost from the runs so far. If it would pass $35, stop and
ask Tom.

## Tests

In `tests/unit/scripts/`, with no model call:

- a story fetched at 13:00 is judged at the 13:00 step when hourly and at the next day's daily
  step when daily;
- a film created after a step's instant is not offered at that step;
- the ranking is cut to the offered films before the top 2 are taken;
- the recheck takes a link rejection whose offered films gained a new one, and leaves a
  classifier rejection, a cluster-stage rejection, and a story whose candidates did not change;
- two cadences of one arrangement get different scratch databases;
- `--cadence daily` gives the same link and cluster cache keys as before;
- the latency, late-film, summary and projection figures, each on a small hand-built run;
- the switch rule at and either side of each limit.

## Acceptance criteria

Each is checked in one sitting, from committed files or one command.

| Criterion | How it is verified |
|---|---|
| `docs/measurements/<date>-neu-3040-link-cadence.md` gives event precision, recall and F1 for each cadence and window in D-3040.1 | Read the doc. `spike_score.py cadence` on a named run reproduces its row |
| It gives projected monthly cost by stage and cluster calls for each | Same command |
| It gives median and 90th-percentile fetch-to-publish latency for each | Same command |
| It gives the late-film counts, and how many the recheck recovered | Same command |
| It gives the share of events that gain a story after the step that created them | Same command |
| It applies D-3040.3 and says whether to change the cadence | Read the doc against this file, committed before the runs |
| If it says to change, a follow-up ticket exists and the doc names it | Open the ticket |
| Spend is at most $35, or Tom raised it | The doc's spend table against each `summary.json` |
| No hold-out story was read | `grep -n -- '--hold-out'` on the new doc finds no command |
| Production code is untouched | `git diff main --stat -- src/upmovies orchestration` is empty |
| The suite passes | `task test`, `task lint` and `task typecheck` |

**No criterion waits.** A replay stands in for days of hourly runs, so nothing here needs a
soak or a validation ticket. The shipping ticket will need one.

## If the rule says to switch

The doc opens a follow-up ticket and gives it these findings, which this spike does not settle:

- **Wait for NEU-3048.** It validates seven nightly runs, and a cadence change would spoil its
  figures.
- **The recheck reopens a rejected story,** which production never does. That needs a design
  and probably an ADR.
- **The per-run health checks go quiet.** With about 10 stories an hour, runs stay under the
  50-story minimum, so neither check fires. They would need a trailing window.
- **Summaries** may need a refresh, depending on D-3040.6's count.
- **Deploys.** The worker's deploy gate refuses while a run is live, and runs would be live
  every hour.
- **NEU-3045** groups near-duplicates within one film's batch. Hourly batches are smaller, so
  it would need to compare against existing events too.

## Out of scope

- Shipping a schedule change.
- Any other interval, such as every four hours. If `hourly-recheck` fails on cost or quality
  alone, the doc may suggest one.
- The digest and notify jobs, which stay daily or weekly.
- Running the sweep or the TMDB ingest more often, which would shrink the late-film problem at
  its source.
- Writing or judging summaries.
- Any read of the hold-out.

## Known approximations

NEU-3031's replay approximations apply to every cadence. These are added:

- **Rankings were computed on the daily candidates.** An hourly step drops the films not yet in
  the catalog and keeps the order. A ranker run at that step could order the rest differently,
  because some of its features read the whole candidate set.
- **The catalog the cluster stage reads is today's,** as in every replay, so at any step it may
  know a status or release date that a real run would not have had.
- **One run each.** Run noise is about 0.03, the same size as the rule's tolerance. The
  week-by-week scores show whether a difference is consistent.
- **The labels are a model's,** and were made from candidates read at the daily step.
