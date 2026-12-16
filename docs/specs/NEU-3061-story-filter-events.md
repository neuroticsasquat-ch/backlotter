# NEU-3061 — Spike: judge the story-type filter on events lost, not stories lost

**Ticket:** NEU-3061 · **Blocked by:** nothing ·
**Related:** NEU-3046 (the filters, their scores and the tooling), NEU-3045 and NEU-3056 (the ship
rule), NEU-3058 (ships `skip`) and NEU-3057 (ships the hourly cadence), both still open ·
**Builds on:** `NEU-3046-story-type-classifier.md`, whose decisions stand unless one here replaces
them, and `../measurements/2026-12-16-neu-3046-story-types.md` (its result) ·
**ADRs:** `../adr/0035-a-classifier-rejects-the-model-judges-identity-the-cluster-call-judges-news.md`

Written by `/personal:planit NEU-3061` on 2026-12-16, from an interview with Tom, before any filter
was measured on events. Where this file and the ticket differ, this file governs. See
[Changes from the ticket](#changes-from-the-ticket).

## Problem

NEU-3046 found no filter ahead of the cluster call that saves 10% of `skip`'s cluster cost. Its keep
rule allowed an `after-link` filter to lose one more should-publish story in four weeks, even when
that story's event was still reported by another. The rule that decides shipping counts events. This
spike judges the same filters on events lost, and replays the winner if there is one.

It is worth little: the cluster stage on `skip` is a projected $12.79 a month, so the 10% bar is
about $1.28 and a perfect filter about $3.70. That is why it buys no labels and trains no new
candidate.

## Facts checked on 2026-12-16

No filter's event figures were read. These are the labels and today's classifier only.

| Label set | Should-publish stories | In an event | Events | Lost by today's classifier |
|---|---|---|---|---|
| Training weeks, all four | 405 | 405 | 269 | 3 stories, 2 events |
| — the picking weeks | 290 | 290 | 202 | 1 story, 1 event |
| — the replay week | 115 | 115 | 69 | 2 stories, 1 event |
| Fixture | 283 | 36 | 22 | none |
| Tom's rulings | 118 | 118 | 72 | 2 stories, no event |

- **Training events:** 210 have one story and 59 have more. 15 have stories on more than one day,
  and 2 have stories on both sides of the split below, so they count in each part. No event holds a
  story that should not publish.
- **The rulings are unread for this purpose.** NEU-3046 had no winner, so no filter has been scored
  on them.
- **What has been seen:** NEU-3046's table, and an in-sample sweep by stories lost (in the ticket).
  Both came before this file.
- **The 16 score files** are gitignored, in one place: `spike-data/types/scores/` in the worktree
  `.claude/worktrees/sweep-task-failure-099066`. They include hours of GPU fine-tuning. The main
  checkout does not have them.

## Vocabulary

NEU-3046's, plus the terms below, for this file and the measurement doc only. `CONTEXT.md` does not
change: nothing ships.

- **Picking weeks**: the training stories fetched from 2026-11-09 up to 2026-11-30.
- **Replay week**: those fetched from 2026-11-30 up to 2026-12-07. The split is on `fetched_at` in
  UTC, as `replay_arrangement.py` and `spike_score.py` cut a window, and not on `day`.
- **True event**: a set of should-publish stories labelled as the same event (NEU-3031). On the
  training weeks the labels are Sonnet 5.5's, in `training.events.3039.jsonl`. In either part an
  event is cut to that part's stories, as the replay's scorer does.
- **Kept event**: a true event with at least one story that passes the filter. For `after-link`
  that story must pass today's classifier too.
- **Lost event**: a true event that is not kept.
- **Late event**: a kept event whose earliest kept story is from a later day than its earliest story.

## Decisions

**D-3061.1 — The keep rule counts events.** It replaces D-3046.6's 0.99 of stories. Over the picking
weeks a filter may lose **at most one true event more than today's classifier**: 2 of 202, since
today's loses 1. Rejected: one a week, the ship rule's own rate. A filter using all of it would sit
at the replay's limit, and it would loosen the rule after the story sweep was seen. Rejected: none.

**D-3061.2 — The winner and its cut-off are picked on the picking weeks alone.** The cut-off is the
highest that meets D-3061.1 there. The replay week takes no part in choosing the cut-off, the passing
candidates or the winner, so the replay tests a choice made without it. Tom ruled this after the
interview. Rejected: picking on all four weeks, which replays the filter on a week that chose it.
Rejected: replaying another training week, which has the same fault and loses NEU-3056's cached
replies. Rejected: replaying the hold-out week, which the rulings check already uses.

**D-3061.3 — The fixture is reported and does not limit the cut-off.** Only 36 of its 283
should-publish stories are in a labelled event, so the event rule cannot be read on it. The doc gives
the stories each filter loses there. Rejected: keeping the 0.99 story rule there, which is the
measure this spike replaces. Rejected: labelling its events, which needs new labels and Tom's time.
The picking weeks suffice to choose a candidate because the rulings, which are hand-labelled and
grouped into events, are read before any replay.

**D-3061.4 — Stories lost are reported and not limited.** A filter may drop repeat coverage of an
event it keeps. So that the cost is visible, the doc gives each filter's should-publish stories lost,
and its **saving on no-news stories alone**: the same estimate with every should-publish story that
today's classifier keeps put back. Rejected: a floor of 0.95 of stories, a number with nothing
measured behind it. Rejected: giving no credit for dropped should-publish stories, which understates
the real saving.

**D-3061.5 — A late event is kept.** The ship rule counts an event as found whatever day it is
published. The doc gives each filter's late events and how many days late, beside today's. Rejected:
counting it as lost.

**D-3061.6 — There are 17 candidates:** NEU-3046's 16 filters, and today's classifier with its
cut-off raised (`today-raised`), which would ship as a settings change. Today's classifier at its own
cut-off is the reference row. Rejected: leaving `today-raised` as a reference, as NEU-3046 had it.

**D-3061.7 — The bar and the estimate are D-3046.8's.** A candidate passes when its estimated
cluster cost on `skip` over the picking weeks is at least 10% below today's classifier's, with the
same rule for the population and the same three fixed costs. The doc also gives each saving with the
costs `fit` finds ($0.0071, $0.0077 and $0.0029 in NEU-3046's doc). That is reported and not judged.

**D-3061.8 — One winner, by D-3046.8's order.** The passing candidate that saves most. If others are
within 2 percentage points of it, the simplest wins: `today-raised` first, then `replace` before
`after-link`, then `words`, `embed`, `tuned`, `average`, then `news` before `type`. If none passes,
the spike ends: the doc says no, and nothing was spent.

**D-3061.9 — The winner is read once on the replay week's labels, before anything is paid for.** It
runs after the freeze commit, at the frozen cut-off, on the out-of-fold scores. It passes when the
winner loses at most one true event more than today's classifier: 2 of 69. A fail ends the spike with
a no. The doc also gives its estimated saving there, which is not judged. This replaces D-3046.7's
out-of-week check: no cut-off is picked on three weeks and read on a fourth any other way.

**D-3061.10 — The winner is checked once against Tom's rulings.** As D-3046.9, with this bar: **at
least 71 of the 72 events kept**, one fewer than today.

- It runs only if D-3061.9 passes, so a filter that fails there leaves the rulings unread.
- The winner, its cut-off and the bars are committed first (the **freeze commit**), with its model's
  SHA-256. For `today-raised` that is the `news.joblib` digest in `ml/models.toml`, and nothing is
  fitted.
- Stories kept of the 118, and how many of the 99 no-news stories are rejected, are reported.
- A fail ends the spike with a no. There is no second candidate and no re-tuning.

Rejected: all 72, which one odd story could fail. Rejected: adding the 115-story floor.

**D-3061.11 — The replay is D-3046.10's:** `identity>cluster-news-skip` over 2026-11-30 to
2026-12-07, `--rep 1`, without the winner and then with it, on one database and one reply cache. The
week is the one NEU-3045 and NEU-3056 replayed, so the results compare.

**D-3061.12 — The ship rule is D-3046.11's, unchanged.** With the filter against without:

1. it finds at most one fewer true event;
2. its event F1 is at most 0.015 lower;
3. its uncached cluster cost is at least 10% lower.

**D-3061.13 — Spend is capped at $5.** Only the replays cost anything: up to $3.60, less what the
cache answers. If the next step would pass the cap, stop and ask Tom.

**D-3061.14 — Nothing under `src/upmovies/` or `ml/` changes.** The work is in `scripts/`, its tests
and the measurement doc.

## What is built

All in `scripts/spike_filter.py`, with no ML library and no model call.

- **`measure --events <file>`** applies D-3061.1 to D-3061.8, on the picking weeks. It sets the replay
  week's stories aside, prints how many, and gives no other figure about them. Without the flag,
  `measure` still gives NEU-3046's table, on all four weeks. With it, `measure` stops if a
  should-publish training story is in no event, or an event holds a story with no score. For each
  candidate and the reference row it writes: the cut-off, events lost,
  stories lost on the picking weeks and the fixture, late events, no-news stories rejected, stories
  added, calls removed, cost, saving, saving on no-news stories alone and saving at the fitted costs.
  Then the passing candidates and the winner. For the winner, or the best candidate if none passes,
  it lists each lost and late event with its headlines.
- **`freeze`** takes the ticket and the bar's unit from the measure report, and accepts
  `today-raised` with no model directory.
- **`replay-week`** (new) applies D-3061.9 from the frozen settings. Like `rulings`, it refuses
  settings that are not the committed ones.
- **`rulings`** judges events when the frozen settings say so, grouping by film and ruled event as
  `ruled_true_events` in `scripts/spike_score.py` does. It still refuses settings that are not the
  committed ones.
- **`scores`** accepts `today-raised`.

`spike_score.py filter` scores the replays unchanged.

## The sequence

1. Commit this file. It must come before any number is read.
2. Copy `spike-data/types/` and `spike-data/dupes/` from the `sweep-task-failure-099066` worktree to
   the main checkout's `spike-data/`, then to the worktree doing this work, with `fixture.jsonl`,
   `archive.jsonl` and `holdout/` if they are missing. Do not remove that worktree before this is
   done.
3. Build and test the tooling on made-up data, and commit it.
4. Run `measure` without `--events`. It must reproduce NEU-3046's table, which proves the copied files
   are the ones it read.
5. Run `measure --events` once. If nothing passes, write the doc and stop.
6. If the winner is not `today-raised`, fit it on every fold with `task ml:run -- final`. A `tuned` or
   `average` winner is fitted on the host's GPU, with no other GPU job, under `nohup`.
7. Freeze, and commit the settings file. This is the freeze commit.
8. Run `replay-week` once. If it fails, write the doc and stop.
9. Score the ruled stories with `apply`, from `spike-data/holdout/window.jsonl`. For `today-raised`
   use `spike-data/holdout/news.scores.jsonl`. Run `rulings` once. If it fails, write the doc and stop.
10. Check the Anthropic key is the funded account's. Replay without the winner, then with it, into
   `replays/3061/`. Use NEU-3056's cluster cache (`replays/cache/cluster.jsonl`, the same file in
   this worktree and the other). Run no `task db:refresh` between the two, and no other daily replay
   of `identity>cluster-news-skip`.
11. Run `spike_score.py filter`, and write the doc. If it is a yes, open the follow-up ticket.

## What is reported

`docs/measurements/<date>-neu-3061-story-filter-events.md`, in NEU-3046's shape:

- **Outcome.** Yes or no, and which step decided it.
- **The candidates:** every figure `measure --events` writes, for all 17 and the reference row.
- **The winner's lost and late events,** if there is a winner; otherwise the best candidate's.
- **The replay week's labels,** if they were read: events and stories lost, late events and the
  estimated saving, beside today's classifier's.
- **The rulings check,** if it ran: the freeze commit, events kept of 72, stories kept of 118, and
  no-news stories rejected of 99.
- **The replay,** if it ran: event precision, recall and F1, events found, stories and calls removed,
  cluster cost and projected month, with and without, and D-3061.12 applied.
- **Spend, commands and approximations.**

## Tests

In `tests/unit/scripts/`, with made-up data and no model call:

- an event is kept by any one story, and lost only when all its stories are rejected;
- the cut-off loses exactly the allowed number of events, and for `after-link` and `today-raised`
  counts the events today's classifier already loses;
- a late event is kept and counted, with its days;
- the saving on no-news stories alone leaves out dropped should-publish stories;
- a story fetched in the replay week changes nothing `measure --events` writes except the count set
  aside, and the split follows `fetched_at` where `day` differs;
- an event with stories on both sides of the split is cut to each part's;
- `replay-week` passes at one event more than today's classifier loses and fails at two, and refuses
  settings that are not the committed ones;
- `today-raised` can win, and comes first within 2 points;
- `measure --events` stops on a should-publish story in no event;
- the rulings check passes at 71 events kept and fails at 70, whatever the story count;
- without `--events`, NEU-3046's existing tests pass unchanged.

## Acceptance criteria

Each is checked in one sitting, from committed files or one command.

| Criterion | How it is verified |
|---|---|
| This file was committed before the tooling and the doc | `git log` on the three paths |
| The doc gives every figure for the 17 candidates and the reference row | `spike_filter.py measure --events` reproduces the table |
| The doc says whether the bar was met, and names the winner if so | Same command |
| If there is a winner, the doc names the freeze commit and gives its events lost in the replay week | `git log` shows the freeze commit before the doc's, and `spike_filter.py replay-week` reproduces the figures |
| If the rulings were read, the doc gives events kept of 72 | `spike_filter.py rulings` reproduces the figures |
| If a replay ran, the doc gives event F1, events found and cluster cost with and without, and applies D-3061.12 | `spike_score.py filter` on the two runs reproduces them |
| If it says to ship, a follow-up ticket exists and the doc names it | Open the ticket |
| Spend is under $5 | The doc's spend table against each `summary.json` |
| No hold-out replay was made | `grep -n -- '--hold-out'` on the new doc finds nothing |
| Production code and `ml/` are untouched | `git diff origin/main --stat -- src/upmovies ml` is empty |
| The suites pass | The pre-commit hook, plus `task lint` and `task typecheck` |

**No criterion waits.** The replay stands in for a week of runs, so nothing needs a soak or a
validation ticket.

## If the rule says to ship

The follow-up ticket inherits NEU-3046's list (§ *If the rule says to ship*), and:

- **A `today-raised` winner** changes `cutoff` in `ml/models.toml`, and the classifier health limits if
  the rejection share moves past them.
- **Readers see fewer sources on some events.** The doc's stories-lost figure says how many.

If the best candidate comes close and misses, the doc says so and opens nothing. Better models
(Sonnet labels for the archive, batch-level filters, feed source as a feature) are a later spike, if
Tom wants one.

## Changes from the ticket

- 210 training events have one story, not 139.
- The winner and its cut-off are picked on the first three training weeks, not all four, and the fourth
  is read once before the rulings (D-3061.2, D-3061.9).
- `today-raised` can win, so there are 17 candidates (D-3061.6).
- The fixture does not limit the cut-off (D-3061.3).
- The rulings bar is 71 of 72 events (D-3061.10).
- Late events, the saving on no-news stories alone and the saving at the fitted costs are reported.
- All of `ml/` stays untouched, not only `ml/src/ml_serve/`.

## Out of scope

- New labels, new or re-tuned models, and batch-level or feed-source filters.
- Any change to production code, to a prompt or to `ml/`.
- Any hold-out replay. The rulings are read for one check of one candidate.
- The hourly cadence (NEU-3057). This spike keeps the daily one.

## Known approximations

NEU-3046's apply, apart from its 0.99 budget. These are added:

- **The cut-off is read on the weeks it is judged on,** by 17 candidates, after a story sweep of the
  same weeks. The picking weeks' figure flatters the winner.
- **The replay week is held out of the choice, but is not untouched.** The ticket's sweep and
  NEU-3046's table included it, and the models that scored the picking weeks were trained on its
  labels too. The rulings are the check on fresher stories.
- **The winner is picked on fewer events:** 202 in place of 269. One event in 202 is a slightly looser
  limit than one in 269.
- **A kept story is not a published event.** The cluster call may still drop the one story a filter
  leaves. Only the replay sees that.
- **The events are Sonnet's groups.** Two events wrongly merged hide a loss, and one wrongly split
  adds one.
- **The limit is small.** One event moves a cut-off.
