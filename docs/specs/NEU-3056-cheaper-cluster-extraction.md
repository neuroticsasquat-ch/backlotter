# NEU-3056 — Spike: make the cluster call's extraction cost less

**Ticket:** NEU-3056 ·
**Related:** NEU-3047 (shipped the arrangement this measures), NEU-3048 (validates it),
NEU-3045 (near-duplicates) and NEU-3040 (cadence), the other two spikes on cluster cost ·
**Builds on:** `NEU-3031-end-to-end-split-spike.md` (the harness and the event score),
`../measurements/2026-12-12-neu-3012-claude-benchmark.md` (the saved Opus and Sonnet replies),
`../measurements/2026-12-03-neu-2778-joining-replay.md` (the casting test) ·
**ADRs:** `../adr/0004-clustering-stays-with-the-llm.md`,
`../adr/0034-cluster-and-summarize-run-on-claude.md`,
`../adr/0035-a-classifier-rejects-the-model-judges-identity-the-cluster-call-judges-news.md`

Written by `/personal:planit NEU-3056` on 2026-12-15, from an interview with Tom, before any arm
was built. Where it and the ticket differ, this file governs. See
[Changes from the ticket](#changes-from-the-ticket).

## Problem

One cluster call does two jobs. It groups a film's new stories into events, and it extracts every
person and organisation each story names. It runs on Opus 5.5 and is $15.25 of the pipeline's
projected $15.43 a month. Extraction is about 45% of that cost. About a third of the extraction is
for stories the same reply drops, and is never stored.

Nobody has measured whether extraction can cost less without hurting the groups or the stored
names. This spike measures two ways offline and ends with a yes or a no for each.

## Facts checked on 2026-12-15

From the saved NEU-3039 replay of `identity>cluster-news` over 2026-11-30 to 2026-12-07, NEU-3012's
saved replies and the code. Figures marked *estimate* come from a throwaway script. The spike
measures them again.

**Cost**

- **The week:** 92 cluster calls, 200 stories, $2.21 uncached.
- **Where it goes** *(estimate)*:

  | Part of the cluster cost | Share |
  |---|---|
  | Extraction | about 45% (42% to 47%) |
  | of which, for stories in an `off_topic` group | about 15% (14% to 15%) |
  | Input | 25% |
  | Thinking | about 22% |
  | The event groups | about 8% |

- **Thinking is billed as output and was not recorded.** Opus 5.5 thinks by default, and
  `replies.jsonl` keeps only the total. The split assumes 2.27 characters per token of JSON, the
  rate in NEU-3012's Opus replies, which do record thinking. NEU-3045's spec quotes 61% and 21%,
  which counted thinking as JSON.
- **What each arm would save** *(estimate)*: skip about 15% ($2.20 a month), split with Haiku 5.5
  about 43% ($6.60), split with Sonnet 5.5 about 19% ($2.90).

**What is dropped**

- 88 of the week's 200 stories were `off_topic`. `_record_mentions` and `_record_organisations`
  (`src/upmovies/link/cluster.py`) store rows only for clustered stories.
- The kept stories carry 247 people, 73 of them tied to a `casting` beat and 41 marked `joining`,
  and 92 organisations, 14 of them tied to an attach or remove beat.

**Who reads the names**

- **The apply step.** `joining_names` reads `mentions` inside `apply_cluster_decisions`, before any
  event is written, to open a new casting card where the model attached a later signing to an old
  one (NEU-2778, ADR-0004's dated note). It fired 0 times in the saved week: Opus 5.5 usually opens
  the new card itself.
- **The resolve stage.** The name, role, department, `title_mentioned`, `event_type` and, in its
  tiebreak, `evidence_span`.
- **Follows.** For a person, whether `event_type` is `casting`. For an organisation, whether it is
  one of the attach or remove types (`src/upmovies/app/follow_queries.py`).
- **The admin resolution page** shows `evidence_span`.

**How far Opus agrees with itself.** NEU-3012 ran 95 casting calls three times. Scored as F1 on
stories neither run dropped:

| | Opus against Opus | Sonnet against Opus |
|---|---|---|
| People named | 0.987 to 0.992 | 0.986 to 0.987 |
| Organisations named | 0.966 to 0.985 | 0.923 to 0.972 |
| People tied to `casting` | 0.958 to 0.959 | 0.918 to 0.944 |
| People marked `joining` | 0.990 to 0.998 | 0.946 to 0.974 |

(Sonnet's people figure is against Opus's first run only, the others against all three.)

**The harness**

- `replay_arrangement.py` caches link verdicts and cluster replies in one `--cache` directory. Two
  runs of one arrangement share every cluster reply, so it cannot repeat a run today without
  `--no-cache`, which asks the link call again too.
- It names the scratch database by arrangement, so two runs of one arrangement cannot overlap.
- `CallResult.thinking_tokens` exists (`src/upmovies/llm/types.py`). The harness does not write it.
- **The shipped arrangement's event F1 spread 0.026** over its three hold-out runs.

## Vocabulary

Used in this file and the measurement doc only. `CONTEXT.md` does not change: nothing ships, and
**extraction** is already defined there under **Resolution**.

- **Control**: the cluster call as production makes it today.
- **Dropped story**: a story the grouping reply puts in a new `off_topic` group.
- **Kept story**: any other story in the reply's groups.
- **Arm**: `skip` or `split`.

## Decisions

**D-3056.1 — Two arms.**

| Arm | What changes |
|---|---|
| `skip` | The prompt says to list no mentions and no organisations for a story put in an `off_topic` group. One call, on Opus 5.5. |
| `split` | Opus 5.5 returns the groups only. A second call, on Haiku 5.5, extracts names from the kept stories. No kept story, no second call. |

Rejected: a low-effort arm, aimed at thinking. It is not about extraction. Rejected: either arm
alone, since `skip` is the fallback if `split` fails.

**D-3056.2 — Haiku 5.5 is `split`'s only model.** If it misses a bar, `split` is a no. Rejected:
falling back to Sonnet 5.5, which would save about $0.70 a month more than `skip` for a second call
and a migration. Rejected: DeepSeek V4-Flash, whose saving differs from Haiku's by cents.

**D-3056.3 — In `split`, extraction runs before the groups are applied.**

1. Opus returns the groups.
2. Haiku extracts from the kept stories, which keep their number `n`.
3. The two replies are merged into one object of today's shape, and `apply_cluster_decisions` runs
   on it unchanged. `joining_names` therefore reads Haiku's answer.

The second call is not told how Opus grouped the stories, so `joining` stays an independent check on
the groups. A story a later rule drops (a stale stage, an unchanged release date) is extracted and
then not stored, as now.

If the second reply does not parse, the film fails as a cluster parse failure does today: nothing is
applied and its stories stay unclustered. The doc reports how often.

Rejected: Opus naming the joiners, which changes the apply code. Rejected: dropping the rule in this
arm, which removes a safeguard ADR-0004 records.

**D-3056.4 — The prompts are cut from production's, and frozen before any paid run.**

- `skip` adds one instruction to the prompt. Nothing else changes.
- `split`'s grouping prompt is today's with the `mentions` and `organisations` contracts and their
  two output keys removed. The definitions of the four organisation event types stay.
- `split`'s extraction prompt holds those two contracts word for word, the event-type vocabulary
  with its definitions, and the output shape.
- Each arm's edit is written once and applied to both `CLUSTER_NEWS_INSTRUCTIONS`, for the replay,
  and `_INSTRUCTIONS`, for the casting test (D-3056.8).
- The prompts live with the harness, not in `src/upmovies/`.
- They are not tuned. One day's replay outside the measured week (2026-11-29) checks that replies
  parse. A prompt may be fixed only if they do not. Then the prompts are committed: the **freeze
  commit**.

**D-3056.5 — Three replays each, on one training week.** Control, `skip` and `split`, three runs
each over 2026-11-30 to 2026-12-07, compared on their averages.

- **Link answers are shared.** All nine runs use the same cached link verdicts, so only the cluster
  call varies.
- **Cluster replies are not shared** between runs, and a crashed run can resume from its own.
- All nine run on the same database, with no `task db:refresh` between them.

Rejected: one run each, which cannot tell a lost event from normal variation. Rejected: all four
training weeks, about $65.

**D-3056.6 — The names bar.** Today's Opus extraction is the reference, since no human has labelled
names. Four scores, each an F1 over stories both runs clustered on the same film:

1. people named, as (story, normalised name);
2. organisations named, as (story, kind, normalised name);
3. people tied to a `casting` beat;
4. people marked `joining: true`.

Names are normalised with `normalize_name`, and read with production's parsers.

- **The floor** is the average over the three pairs of control runs.
- **An arm's score** is the average over its nine pairs with the control runs.
- **An arm passes** when all four scores are at most 0.05 under the floor.

Reported and not judged: agreement on role, department, `title_mentioned`, and whether
`evidence_span` appears in the story. Organisations tied to an attach or remove beat are too few to
score, so the doc lists every one on which an arm and control differ.

Rejected: a 0.03 bar. Rejected: Tom ruling on the differences. Rejected: running the resolve stage
on both, which needs live TMDB requests and hides errors the resolver absorbs.

**D-3056.7 — The ship rule, fixed before any run.** On averages over three runs, against control, an
arm is worth shipping when it passes the names bar and:

1. it finds at most one fewer true event;
2. its event F1 is at most 0.015 lower;
3. its uncached cluster cost, with both calls counted, is at least 10% lower.

Decided on unrounded figures. The last three are NEU-3045's rule, so the two spikes can be compared.
Rejected: a 25% saving for `split`. Rejected: no loss at all, which a harmless arm would fail about
half the time.

**D-3056.8 — The casting test, only for an arm that passes both.** The training week never triggers
the NEU-2778 rule, so the replay cannot show whether an arm breaks it.

- The arm runs once over NEU-2741's 95 labelled decisions, as NEU-3012 ran them
  (`replay_cluster_casting_rule.py`, then `score_cluster_casting_reroute.py --joining
  --labelled-only` with the stage and cast files).
- It uses the arm's edit of `_INSTRUCTIONS`, the prompt the marks were set on. The news-value
  paragraph would drop continuations for a reason that has nothing to do with the arm.
- `split`'s two replies are merged before scoring, as in D-3056.3.
- **It passes at NEU-3012's marks:** at least 31 of 37 later signings end as a new casting event,
  and at least 16 of 24 continuations end attached. Opus today gets 36, and 19 or 20.

An arm that fails is a no. Rejected: running it first, for both arms. Rejected: leaving the rule
untested.

**D-3056.9 — If both arms pass everything, the doc recommends `split`.** It costs least. Rejected:
`skip`, which is simpler but saves about $4.40 a month less.

**D-3056.10 — Spend is capped at $25** for this ticket. If the next step would pass it, stop and ask
Tom.

| Use | Estimate |
|---|---|
| Control, three runs | $6.60 |
| `skip`, three runs | $5.70 |
| `split`, three runs | $3.80 |
| The casting test, both arms | $3.60 |
| The parse check | under $1 |

**D-3056.11 — Nothing under `src/upmovies/` changes.** The work is in `scripts/`, their tests and
the measurement doc.

## What is built

- **`scripts/replay_arrangement.py`**
  - Two arrangements, `identity>cluster-news-skip` and `identity>cluster-news-split`, each the
    shipped one with a different cluster step.
  - `--rep <n>`: goes into the cluster cache key and nowhere else. Unset, behaviour and cache keys
    are as now. The default output directory carries it.
  - `thinking_tokens` in each `replies.jsonl` row and in the cluster cache. A cached reply without it
    reads as unknown, never as 0.
  - `split`'s second call is written with its own stage name in `replies.jsonl` and `summary.json`,
    so its cost and tokens stay apart. That name is the harness's. It is not a member of the
    production stage set.
  - The cluster cost by part (input, thinking, groups, extraction for kept and for dropped stories)
    in `summary.json`, so the cost split is reproduced from committed files. `replies.jsonl` quotes
    stories and stays gitignored.
  - `mentions.jsonl` beside `events.jsonl`: one row per stored person and organisation, with story
    URL, film and the extracted fields, read from the scratch database before it is dropped.
- **`scripts/spike_score.py`**: an `extraction` subcommand. It takes the nine runs, the labels and
  the events, and prints the cost split, every score in D-3056.6, the three averages in D-3056.7,
  and each arm's verdict.
- **`scripts/replay_cluster_casting_rule.py`**: able to send an arm's prompt or prompts and write one
  merged reply per payload, which the existing scorer reads unchanged.

NEU-3040 and NEU-3045 also plan changes to the first two scripts. Each adds a flag or a subcommand
that is off by default, so whichever merges later rebases. None waits for another.

## What is reported

`docs/measurements/<date>-neu-3056-cluster-extraction.md`, in the shape of NEU-3039's:

- **Outcome.** Yes or no for each arm, by D-3056.6 to D-3056.8, and the recommendation.
- **The cost split of the control runs,** with thinking from the API's count: input, thinking,
  groups, extraction for kept stories, extraction for dropped ones. The visible reply's tokens are
  still divided between its parts by characters, and the doc says so.
- **Each run:** event precision, recall and F1, events found, stories kept and dropped, calls made,
  parse failures, and uncached cost by call. Then each arm's averages beside control's.
- **Thinking in `split`'s grouping call** against control's, since a shorter task may think less.
- **Names:** the floor, each arm's four scores, the reported-only fields, and the listed organisation
  differences.
- **The casting test,** if it ran.
- **Projected monthly cost:** $15.25 times the ratio of the arm's uncached cluster cost to
  control's, plus $0.18 for the other stages.
- **Spend, commands and approximations.**

The nine runs' `summary.json`, and `events.jsonl` and `mentions.jsonl` gzipped, are committed beside
the doc, with `evidence_span` left out of `mentions.jsonl` since it quotes the story. The span check
in D-3056.6 is computed by the replay and kept as a yes or no per row.

## The sequence

`spike-data/` and `replays/` are gitignored and live in the main checkout. Run from there, or copy
the inputs in.

1. Build and test the tooling.
2. Check the Anthropic key is the funded account's. Replay 2026-11-29 once with each arm and check
   that replies parse.
3. Commit the prompts. This is the freeze commit.
4. Run control, `skip` and `split` for rep 1, then reps 2 and 3. Check the cap before each rep.
5. Run `spike_score.py extraction`.
6. Run the casting test for an arm that passes the names bar and the ship rule.
7. Write the doc. If an arm is a yes, open the follow-up ticket and name it in the doc.

## Tests

In `tests/unit/scripts/`, with no model call:

- each arm's edit applies to both production prompts, and fails loudly if the text it cuts is not
  found exactly once;
- `split`'s grouping prompt names neither output key and still defines the four organisation types;
- the merged reply: the second call sees only kept stories, under their original `n`; an attach group
  counts as kept; no kept story makes no second call; the merged text goes through production's three
  parsers;
- a second reply that does not parse leaves the film's stories unclustered;
- without `--rep`, the cluster cache key is the same as before; two reps differ; the link verdict
  key ignores it;
- a cached reply with no thinking count reads as unknown;
- the four scores on small hand-made runs, including a story only one run clustered, which is left
  out;
- the names bar and the ship rule at and either side of each limit.

## Acceptance criteria

Each is checked in one sitting, from committed files or one command.

| Criterion | How it is verified |
|---|---|
| The doc gives the control's cost split with thinking from the API's own count | `spike_score.py extraction` reproduces the table |
| The doc gives each arm's cluster cost and event precision, recall and F1, per run and averaged, beside control's | Same command |
| The doc gives each arm's four name scores and the floor | Same command |
| The doc applies D-3056.6 and D-3056.7 and says yes or no for each arm | Same command prints the verdicts. Read them against this file, committed before the runs |
| An arm that reached the casting test has its two counts in the doc | `score_cluster_casting_reroute.py` on the saved replies reproduces them |
| The prompts were frozen first | `git log` shows the freeze commit before the doc's, and no prompt changed after it |
| If an arm is a yes, a follow-up ticket exists and the doc names it | Open the ticket |
| Spend is at most $25, or Tom raised it | The doc's spend table against each `summary.json` |
| No hold-out story was replayed | `grep -n -- '--hold-out'` on the new doc finds no command |
| Production code is untouched | `git diff main --stat -- src/upmovies` is empty |
| The suites pass | `task test`, `task lint` and `task typecheck` |

**No criterion waits.** A replay stands in for a week of runs, so nothing needs a soak or a
validation ticket.

## Manual steps

- **Only if the cap would be passed:** Tom decides whether to raise it.

## If an arm is a yes

The follow-up ticket inherits these, which this spike does not settle:

- **NEU-3048 closes first.** It is validating seven nightly runs of the prompt this would change.
- **The prompts are pinned.** A unit test holds `CLUSTER_NEWS_INSTRUCTIONS` and `_INSTRUCTIONS` to the
  hold-out's checksums (NEU-3047, D-3047.10). Shipping changes them, with a new prompt version, and
  that ticket decides whether a hold-out replay is needed, as NEU-3047's was.
- **`split` needs a fifth stage.** `ingest.llm_call` and `ingest.run_llm_usage` check-constrain
  `stage`, so it takes a migration, settings for its provider and model, the boot check, and
  `CONTEXT.md`'s **Stage** entry. It also needs an ADR beside ADR-0034.
- **`split` adds a second way for a film to fail** each night, and the retry behaviour to go with it.
- **NEU-3045 and NEU-3040 change the base.** Fewer stories per call, or more calls, move both arms'
  savings.

## Changes from the ticket

- The split arm's model is settled as Haiku 5.5 alone (D-3056.2).
- Each arm runs three times, and the rules read averages (D-3056.5).
- A names bar, a casting test and a $25 cap are added (D-3056.6, D-3056.8, D-3056.10).
- If both arms pass, `split` is recommended (D-3056.9).

## Out of scope

- Any change to production code, and shipping either arm.
- The cost of thinking, including any effort but the default.
- Shorter keys or fewer fields in the extraction contract. Key names alone are about a fifth of the
  cluster cost *(estimate)*. If both arms fail, this is the next thing to try.
- Settling stories without a cluster call (NEU-3045), and the run cadence (NEU-3040).
- Replaying the hold-out or reading its rulings.
- Whether today's extraction is right. The bar asks only whether an arm matches it.
- The resolve and summarize stages.

## Known approximations

NEU-3031's replay approximations apply. These are added:

- **The reference is a model.** Where Opus is wrong and an arm is right, the arm loses points.
- **The true events are Sonnet 5.5's labels,** and it missed its accuracy bar on the fixture
  (NEU-3037).
- **The week is small.** It has 69 true events, about 73 casting mentions and 41 joiners, so one
  joiner is worth about 0.02.
- **The bar was set with Sonnet's figures in view.** Nobody had seen Haiku's.
- **The casting test uses `_INSTRUCTIONS`,** not the cluster-news prompt production mostly sends.
- **Link verdicts are shared,** so the runs show the cluster call's variation and not the pipeline's.
