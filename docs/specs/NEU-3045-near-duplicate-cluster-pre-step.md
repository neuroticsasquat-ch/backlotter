# NEU-3045 — Spike: settle near-duplicate stories without a cluster call

**Ticket:** NEU-3045 · **Blocked by:** NEU-3038 (done) ·
**Related:** NEU-3047 (shipped the arrangement this sits in front of), NEU-3040 (cadence) and
NEU-3046 (story types), the other two spikes ·
**Builds on:** `NEU-3031-end-to-end-split-spike.md` (the harness and the event score),
`NEU-3039-more-taggers-and-tmdb-people-signals.md` (revised labels), `NEU-3038-hold-out-reading.md`
(the rulings) ·
**ADRs:** `../adr/0004-clustering-stays-with-the-llm.md`,
`../adr/0035-a-classifier-rejects-the-model-judges-identity-the-cluster-call-judges-news.md`

Written by `/personal:planit NEU-3045` on 2026-12-15, from an interview with Tom, before any
step was built. Where it and the ticket differ, this file governs. See
[Changes from the ticket](#changes-from-the-ticket).

## Problem

Almost all of the pipeline's model spend is the cluster call: $15.25 of `identity>cluster-news`'s
projected $15.43 a month. When several outlets report one development, each story goes to that
call. A step that recognised the repeats could give them the first story's outcome without
sending them.

Nobody has measured how many stories such a step would settle, how often it would be wrong, or
what it would do to event F1 and cost. This spike measures that offline and ends with a yes or a
no.

## Facts checked on 2026-12-15

From the saved NEU-3039 replay of `identity>cluster-news` over 2026-11-30 to 2026-12-07, the
training labels, the local copy of production and the code. The figures marked *estimate* come
from a throwaway script. The spike measures them again.

- **The arrangement is settled.** NEU-3038 adopted `identity>cluster-news` and NEU-3047 shipped
  it. The ticket's `today` figures (event F1 0.601, $15.87) are out of date. The shipped
  arrangement scored 0.694 on the exploration week (precision 0.782, recall 0.623).
- **The cluster call now judges news value too.** Reactions, explainers and roundups reach it.
  In the saved week 88 of its 200 stories were dropped as `off-topic`.
- **Most calls hold one story.** 62 of the week's 92 cluster calls. Grouping inside a batch
  always sends one story, so it never skips a call. It only makes a call smaller.
- **The saving is small** *(estimate)*. A call costs about $0.0095 plus $0.0070 a story. Of the
  200 stories, 45 repeat a true event the film's earlier stories already reported. Settling
  exactly those would save about 15% of the cluster stage, or $2.30 a month.
- **Text match alone looks too weak** *(estimate)*. Over the four training weeks, 706 stories
  pass the news classifier and have a labelled film. Character 4-shingle Jaccard on headline and
  dek, each batch's earliest story kept as the representative:

  | Threshold | Stories settled | Precision, mixed pairs counted as wrong |
  |---|---|---|
  | 0.15 | 22.1% | 0.762 |
  | 0.20 | 13.0% | 0.788 |
  | 0.25 | 6.5% | 0.824 |
  | 0.30 | 3.5% | 0.762 |

  Counting only pairs where both stories are news, same-day precision is 0.96 to 0.99. The
  errors are mixed pairs, such as "Robert Pattinson Is the New James Bond" with "What Robert
  Pattinson's James Bond Casting Says About the State of Hollywood".
- **Matches across days look worse** *(estimate)*. At 0.2, 12 of 40 scored pairs 1 to 3 days
  apart share an event, and 7 of 54 pairs 4 to 14 days apart.
- **Release dates are too rare to settle anything.** The week's replies hold two groups typed
  `release_date`, with 4 stories. Production has rejected 42 stories on a `release-date-*` note
  in its history, 6 of them fetched in the four training weeks. The prompt sends a restated date
  to `off_topic`, so the apply branch (`src/upmovies/link/cluster.py:1036-1078`) rarely runs.
- **Production never stored the model's claimed date.** Neither the notes nor the decision log
  carry it, so the ticket's agreement check has no production data.
- **The replay does not rewind a film's release date.** `apply_cluster_decisions` and the prompt
  read today's, so a story that broke a date can look like a restatement.
- **Extraction is most of the cluster call's cost** *(estimate)*. The `mentions` and
  `organisations` lists are about 61% of it. About 21% is extraction for stories the same reply
  drops, which is never stored.
- **`transformers` 4.57.6 is already in `ml/uv.lock`,** through GLiNER, and is enough to run a
  small sentence encoder. No dependency changes.

## Vocabulary

Used in this file and the measurement doc only. `CONTEXT.md` does not change: nothing ships.

- **Batch**: one film's stories in one cluster call.
- **Representative**: a story that is sent to the cluster call and that others may follow.
- **Settled story**: a story not sent, because it matched a representative or a story already in
  one of the film's events.
- **Mixed pair**: two stories of which exactly one should publish.

## Decisions

**D-3045.1 — Near-duplicates only.** No release-date extractor is built. The doc reports how
many release-date groups and stories the saved replay and production hold, and stops there.
Rejected: building the extractor, which would be measured on a handful of stories and could not
reach the 10% bar. Rejected: closing the ticket on the estimates above, which rest on one week
and a throwaway script.

**D-3045.2 — Two cases, measured separately.** Each has its own threshold and its own verdict.

| Case | A new story is compared with | If it matches |
|---|---|---|
| `batch` | the representatives in its own batch | it takes the representative's outcome |
| `event` | stories already in the film's events, at most 14 days older | it attaches to that event |

`event` is the only case that can skip a whole call. It also matters more if NEU-3040 moves to
hourly runs, where batches shrink. Rejected: `batch` alone, as the ticket has it.

**D-3045.3 — Three similarity measures, fixed now.** Each reads the headline, a space and the
dek.

1. Character 4-shingle Jaccard, on lower-cased text with accents and punctuation removed.
2. Cosine of `sentence-transformers/all-MiniLM-L6-v2` embeddings.
3. Cosine of `BAAI/bge-small-en-v1.5` embeddings.

Both encoders run on CPU as published, with the pooling their model cards give. MinHash is
dropped: it approximates Jaccard for large sets, and a batch holds at most a few dozen stories.
Nothing is fine-tuned, and no fourth measure is added after seeing results.

**D-3045.4 — How stories are settled.** In a batch, stories are taken in order of publication
time (fetch time if there is none), then story id. A story whose best match among the
representatives so far is at or over the threshold is settled and follows that one. Otherwise
it becomes a representative. A settled story never becomes a match for another, so matches
cannot chain. If both cases run, `event` is tried first.

**D-3045.5 — What counts as right.** A settled story is scored with the story it followed:

- **right** when both belong to the same true event;
- **wrong** when they belong to different true events, or when the pair is mixed;
- **unscored** when neither should publish. The outcome is the same either way. These count as
  settled and are left out of precision, and the doc gives their number.

For `event`, the followed story is always one in a true event, so a match by a story that should
not publish is wrong.

Rejected: counting a mixed pair as wrong only when the news story follows the other one. It is
closer to the event score, but it puts reaction pieces in published events. Rejected: leaving
mixed pairs out, which production could not do.

**D-3045.6 — The replay bar, judged on the training weeks.** A case passes when, for one
measure, it settles at least 10% of the population's stories at a precision of at least 0.95.

- **The population** is the four training weeks' stories (2026-11-09 to 2026-12-07) that score
  at or over the news classifier's cut-off and have a labelled film. A batch is one film and one
  `day`.
- **Scored out of week.** The threshold is picked on three weeks and scored on the fourth, four
  times, and the four results are pooled. The pick is the lowest threshold, on a 0.01 grid, with
  precision of at least 0.95 on those three weeks. If none exists, that fold settles nothing.
- **The frozen threshold** is the same pick over all four weeks.
- If several measures pass for one case, the one that settles more stories is used.

If neither case passes, the spike ends here: the doc says no, and no model call is made.

**D-3045.7 — One check against Tom's rulings, only for a case that passes.** The measures,
thresholds and bar are committed first (the freeze commit). Then the case is scored once on the
456 stories in `tests/fixtures/link/holdout_rulings.json`, with D-3045.4 and D-3045.5 unchanged.
A pooled story joins if it scores at or over the news classifier's cut-off and has a ruled film.

- No replay of the hold-out, no model call and no `--hold-out` command.
- **Under 0.95 precision the case stops:** it is not replayed, and the doc says no.
- **Under 20 scored stories the check is inconclusive:** the doc says so and the case goes on to
  the replay.
- Nothing is re-tuned afterwards, whatever it shows.

Rejected: leaving the rulings unread, since the training labels are Sonnet's and Tom's rulings
are the only human check. Rejected: replaying the hold-out with and without the step, about
$2.70 a run and a second reading of it.

**D-3045.8 — The replay.** `identity>cluster-news` over 2026-11-30 to 2026-12-07, twice: without
the step, then with every case still standing. Both runs use the same database, the saved
out-of-fold scores and the reply cache. A call the step does not change is answered from the
cache, so the runs differ only where the step acted.

**D-3045.9 — The ship rule, fixed before any run.** The step is worth shipping when all three
hold, with the step against without:

1. it finds at most one fewer true event;
2. its event F1 is at most 0.015 lower;
3. its uncached cluster cost is at least 10% lower.

Decided on unrounded figures. Rejected: NEU-3040's 0.03 tolerance, which allows two lost events
for about $1.50 a month. Rejected: reporting with no rule.

**D-3045.10 — Spend is capped at $6** for this ticket, apart from NEU-3031's $120. Each run
costs at most about $2.30 uncached. If the run without the step leaves less than $2.50, stop and
ask Tom before the second.

**D-3045.11 — Nothing under `src/upmovies/` changes.** The work is in `scripts/`, `ml/`, their
tests and the measurement doc. `ml/` gains no dependency.

## What is built

- **`ml/src/spike_ml`**: an `embed` command. It reads the harness's rows and writes one line per
  story, `{"url", "vector"}`, for a named encoder. The shape joins the contract in
  `contract.py`.
- **`scripts/spike_dupes.py`** (new), importing no ML library. Cosine is plain arithmetic on the
  vectors file.
  - `measure`: the population, all three measures, both cases, the out-of-week scores, the
    frozen threshold and the verdict on the bar.
  - `rulings`: D-3045.7, from a frozen settings file. It refuses to run if that file differs
    from the committed one.
  - The settling rule is one pure function. `measure`, `rulings` and the replay all call it.
- **`scripts/replay_arrangement.py`**: `--settle <frozen settings file>`, off by default. With it
  off, behaviour and cache keys are unchanged. With it on, in `_cluster_film`:
  1. `build_cluster_request` runs as now;
  2. settled stories are taken out of the prompt's `new_stories`, and the others keep their `n`;
  3. after the reply, each `batch` story's `n` is added to the group that holds its
     representative, and each `event` story gets a group attaching it to its event;
  4. `apply_cluster_decisions` runs on the edited reply with the original plan, so every apply
     rule still runs;
  5. when every story is settled, no call is made and step 3's groups are the whole reply.

  A story can be settled by `event` only if that event is in the plan's `existing_event_ids`. A
  representative the reply leaves out leaves its followers unclustered too, as production would.
  `replies.jsonl` keeps the model's own reply, and `summary.json` gains the settings, the stories
  settled by case, and the calls skipped.
- **`scripts/spike_score.py`**: a `settle` subcommand. It takes the two runs, the labels and the
  events, and prints every replay figure the doc needs, with the ship rule's verdict.

## What is reported

`docs/measurements/<date>-neu-3045-cluster-pre-steps.md`, in the shape of NEU-3039's:

- **Outcome.** Yes or no for each case, by D-3045.6, D-3045.7 and D-3045.9.
- **Pairs.** For each measure and case at its frozen threshold: precision and recall of "same
  true event" over all pairs, then stories settled, right, wrong and unscored, out of week and
  over all four weeks.
- **Errors.** The wrong pairs at the chosen threshold, by kind (different event, mixed), with a
  few headlines.
- **Release dates.** The counts from D-3045.1.
- **The rulings check,** if it ran: the freeze commit, the scored count and the precision.
- **The replay,** if it ran: event precision, recall and F1, true events found, stories settled,
  calls made and skipped, and cluster cost, with and without. Projected monthly cost is $15.25
  times the ratio of the two uncached cluster costs, plus $0.18 for the other stages. `today` is
  not replayed, so `projection()` is not used as it is.
- **What shipping would lose.** The people and company mentions the run without the step
  extracted from the stories the step settles. Nobody would extract them, and the resolve stage
  reads them.
- **Spend, commands and approximations.**

## The sequence

`spike-data/` and `replays/` are gitignored and live in the main checkout. Run from there, or
copy the inputs in.

1. Build and test the tooling.
2. Embed the training rows with both encoders. Run `measure`.
3. If no case passes D-3045.6, write the doc and stop.
4. Commit the frozen settings file. This is the freeze commit.
5. Embed the pooled stories' rows from `spike-data/holdout/window.jsonl`. Run `rulings` once.
6. If a case still stands, check the Anthropic key is the funded account's and replay without
   the step, then with it. Run no `task db:refresh` between the two, and no other replay of
   `identity>cluster-news`: the scratch database is named by arrangement.
7. Write the doc.

## Tests

In `tests/unit/scripts/`, with no model call:

- the settling rule: the earliest story is the representative; matches do not chain; a story
  under the threshold is sent; `event` is tried before `batch`; an event story over 14 days older
  is not matched;
- scoring: a same-event pair is right, a different-event pair and a mixed pair are wrong in
  either order, and a pair where neither should publish is unscored;
- the threshold pick: the lowest that holds 0.95, and none when none does; the held-out week
  never informs its own threshold;
- the bar at and either side of each limit, and the ship rule the same;
- the edited reply: followers join their representative's group, a dropped representative drops
  its followers, an `event` story attaches to the right number, and a fully settled batch makes
  no call;
- without `--settle`, the cluster cache key is the same as before;
- `rulings` refuses a settings file that is not the committed one.

In `ml/tests/`, the `embed` output shape, with a stub encoder.

## Acceptance criteria

Each is checked in one sitting, from committed files or one command.

| Criterion | How it is verified |
|---|---|
| The doc gives pair precision and recall, and the share of stories settled, for each measure and case | `spike_dupes.py measure` reproduces the tables |
| The doc says whether each case met D-3045.6's bar | Same command |
| The doc gives the release-date counts | Read the doc |
| If a case passed, the doc names the freeze commit and gives the rulings check's precision and scored count | `git log` shows the freeze commit before the doc's, and `spike_dupes.py rulings` reproduces the figures |
| If a replay ran, the doc gives event F1, events found and projected monthly cost with and without the step | `spike_score.py settle` on the two runs reproduces them |
| The doc applies D-3045.9 and says whether to ship | Read it against this file, committed before the runs |
| If it says to ship, a follow-up ticket exists and the doc names it | Open the ticket |
| Spend is at most $6, or Tom raised it | The doc's spend table against each `summary.json` |
| No hold-out replay was made | `grep -n -- '--hold-out'` on the new doc finds no command |
| Production code is untouched | `git diff main --stat -- src/upmovies ml/pyproject.toml ml/uv.lock` is empty |
| The suites pass | `task test`, `task lint`, `task typecheck` and `task ml:test` |

**No criterion waits.** A replay stands in for a week of runs, so nothing needs a soak or a
validation ticket.

## Manual steps

- **Only if the cap would be passed:** Tom decides whether to raise it.
- **Merging redeploys the inference service.** The `backlotter-ml` resource watches `ml/**`, so
  this PR restarts it with the same models. Merge when no link run is live, then check
  `/health`.

## If the rule says to ship

The follow-up ticket inherits these, which this spike does not settle:

- **ADR-0004** keeps grouping and attaching with the model and rejected embeddings. Shipping the
  step needs an ADR that amends it.
- **Mentions are lost** for settled stories, as counted above.
- **Where the encoder runs.** The inference service is the natural place, if an embedding
  measure won.
- **NEU-3040.** An hourly cadence shrinks batches and changes both cases' figures.
- **NEU-3048** validates seven nightly runs. Ship after it closes.

## Changes from the ticket

- Release-date extraction is dropped, along with its coverage and agreement figures (D-3045.1).
- Stories are also compared with the film's existing events (D-3045.2).
- MinHash is dropped (D-3045.3).
- The 0.95 bar is read on settled stories and out of week, and mixed pairs count as wrong
  (D-3045.5, D-3045.6). Precision and recall over all pairs are still reported.
- The rulings are read for a pair check only. That settles the ticket's conflict between scoring
  on them and running no `--hold-out` command (D-3045.7).
- A ship rule and a spend cap are added (D-3045.9, D-3045.10).
- `spike_score.py settle` replaces `replay` as the command that reproduces the replay's figures.

## Out of scope

- Any change to production code or to the cluster prompt.
- **The cost of extraction.** It is a larger share of the cluster call than a perfect
  near-duplicate step could save, but reducing it means changing the prompt or splitting the
  call. It needs its own ticket.
- A release-date extractor, and rewinding release dates in the replay.
- Settling stories that repeat one the cluster call already dropped. Production clears a dropped
  story's film, so there is nothing to compare with.
- Replacing the cluster call with an embedding pass (ADR-0004), and fine-tuning a model to
  cluster.
- Replaying the hold-out, and the summarize and resolve stages.

## Known approximations

NEU-3031's replay approximations apply. These are added:

- **The labels are Sonnet 5.5's,** and it missed its accuracy bar on the fixture (NEU-3037).
- **The population is built from labels, not link verdicts.** A story the labeller gave no film
  is left out even if the link call would link it. So is one the reject rule rejected, which was
  never labelled.
- **`event` is measured against true events,** not the events a run published. The replay uses
  the published ones.
- **One run each.** The cache removes noise from calls the step did not change, but a changed
  call is asked once.
- **The week is small.** 69 true events, and one is worth 0.014 of recall.
