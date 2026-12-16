# NEU-3046 — Spike: filter no-news stories before the cluster call, with and without story types

**Ticket:** NEU-3046 · **Blocked by:** NEU-3038 (done) ·
**Related:** NEU-3047 (shipped the arrangement this measures), NEU-3045 (near-duplicates),
NEU-3056 (extraction) and NEU-3040 (cadence), the other three spikes, all done; NEU-3058 and
NEU-3057, which ship the last two ·
**Builds on:** `NEU-3031-end-to-end-split-spike.md` (the harness and the event score),
`../measurements/2026-12-13-neu-3037-exploration.md` (today's news classifier),
`NEU-3039-more-taggers-and-tmdb-people-signals.md` (revised labels, the archive),
`NEU-3038-hold-out-reading.md` (the rulings) ·
**ADRs:** `../adr/0033-a-rule-may-reject-a-story-only-the-model-links-one.md`,
`../adr/0035-a-classifier-rejects-the-model-judges-identity-the-cluster-call-judges-news.md`

Written by `/personal:planit NEU-3046` on 2026-12-15, from an interview with Tom, before any label
was bought or model trained. The baseline moved to NEU-3056's `skip` prompt the same day, by Tom's
ruling, once that spike's result was in (D-3046.14). Where this file and the ticket differ, this
file governs. See
[Changes from the ticket](#changes-from-the-ticket).

## Problem

The cluster call is $15.25 of the pipeline's projected $15.43 a month, and about half the stories
it reads should not publish. They are interviews, reactions and roundups about a tracked film. They
pass today's news classifier, the identity link call links them to the right film, and the cluster
call is paid to drop them. It also publishes some of them.

A better filter ahead of the cluster call would save that money and some of those wrong events.
Nobody has measured whether a cheap model can do it without losing real news, or whether knowing a
story's type helps. This spike measures both offline and ends with a yes or a no.

## Facts checked on 2026-12-15

From the saved NEU-3039 replay of `identity>cluster-news` over 2026-11-30 to 2026-12-07, the
training labels, the local copy of production and the code. Figures marked *estimate* come from
throwaway scripts. The spike measures them again.

**Why the ticket's aim moved**

- **The link call is not worth protecting.** It is $0.11 a month. The ticket's replay bar counts
  stories kept from it.
- **The ranker has no room.** Its top 2 keep the right film for 0.995 of should-publish training
  stories.
- **The training events have no type.** `training.events.3039.jsonl` names each event with a free
  slug, such as `only-story` or `sam-heughan-casting`.

**What a filter could save**

- **The saved week:** 92 cluster calls and 200 stories. 95 of the 200 should not publish by the
  labels.
- **What the week costs:** $2.14 uncached on production's prompt and $1.80 on `skip`, each the mean
  of NEU-3056's three runs.
- **On `skip`** *(estimate, a fit over its 276 calls)*, a call costs $0.0077, plus $0.0070 for a
  story that should publish and $0.0037 for one that should not.
- **A perfect filter** *(estimate)* removes those 95 stories and 34 whole calls. That is 34% of
  `skip`'s cluster cost, about $4.40 a month, and 17 stories the replay wrongly published. On
  production's prompt it would be 44%, about $6.60.
- **Today's classifier cannot be pushed further.** Over the four training weeks 706 stories pass it
  and have a labelled film, and 402 of them should publish. On those 706 its AUC is 0.81, against
  0.94 on all stories.
- **Quick tests of cheap models** *(estimate)*, out of week, at a cut-off keeping 0.99 of the 402:

  | Model | No-news stories rejected, of 304 | Saving on `skip` | On production's prompt |
  |---|---|---|---|
  | Today's classifier, cut-off raised | 0.05 | 2.0% | 2.8% |
  | bge-small, logistic regression, trained on the 706 | 0.18 | 3.1% | 4.4% |
  | Word counts, trained on the 706 | 0.16 | 2.8% | 4.5% |
  | Word counts and two encoders averaged, trained on 1,903 news-value labels | 0.32 | 7.1% | 10.7% |

  The last lost 2 should-publish stories in that week. More labels helped most. None reaches the
  10% bar on `skip`.

**What the other spikes found** (merged the same day, after the interview)

- **NEU-3056 recommends `skip`,** a prompt that lists no names for a story it drops. It cuts the
  cluster cost by 16%, to a projected $12.79 a month, and NEU-3058 ships it once NEU-3048 closes.
- **NEU-3040 recommends hourly runs with a daily recheck,** which NEU-3057 ships. It makes 45% more
  cluster calls, each with fewer stories, so removing a story removes a whole call more often. This
  spike keeps the daily cadence.

**Labels**

- **Only 1,903 training stories have a news-value label.** Sonnet 5.5 labelled 3,254 of the 7,026,
  and answered null where the story is not about a film. The frozen reject rule took the other
  3,772 unasked.
- **`spike-data/archive.jsonl` holds 30,520 stories** fetched from 2026-06-27 to 2026-11-08, less
  the fixture's, with headline and dek. Haiku 5.5 read all of them for their titles for $1.53.
- **The fixture has hand labels for both questions.** 499 of its 1,175 stories are about a film and
  carry a hand-labelled news value, with `event_type` and `exclusion_category`. Sonnet's news value
  agreed on 0.85 of the stories both put on the same film (NEU-3037).
- **Production already names five kinds of no-news story:** `reaction`, `roundup`,
  `streaming-move`, `interview-quote` and `downstream` (`_NOT_NEWS_CATEGORIES` in
  `src/upmovies/link/linker.py`).

**The rulings.** Of the 456 in `tests/fixtures/link/holdout_rulings.json`, 118 should publish and
today's classifier keeps 116 of them. Another 99 pass it, are about a film, and should not publish.

**The harness**

- `replay_arrangement.py --news-scores` takes any file of `{"url", "score"}` and rejects under
  0.05117. A link verdict does not depend on the other stories in its batch (NEU-3037's
  approximation). So a filter in either position can be replayed from a score file, with no change
  to the harness.
- `transformers`, `accelerate` and scikit-learn are in `ml/uv.lock`. SetFit is not.

## Vocabulary

Used in this file and the measurement doc only. `CONTEXT.md` does not change: nothing ships.

- **Story type**: one label for what a story is, from D-3046.2's list. It is not an event type: an
  event type describes a beat.
- **No-news type**: a story type whose stories never carry news value.
- **Filter**: a model, what it predicts, and its position (D-3046.4 to D-3046.6).
- **`skip`**: NEU-3056's arm, the cluster-news prompt with one more sentence. The baseline here.
- **Today's classifier**: the news-value classifier ADR-0035 ships, at its 0.05117 cut-off.

## Decisions

**D-3046.1 — The aim is the cluster call.** A filter is judged on the cluster cost it saves and the
events it loses. Rejected: the ticket's aim, a feature for the news classifier and the ranker with
a bar on the link call's stories. Rejected: types only to help NEU-3045's matching pass its bar,
which that ticket's doc leaves to a new spike.

**D-3046.2 — The story types.**

| | Types |
|---|---|
| News | the cluster call's event types (`_VALID_TYPES` in `src/upmovies/link/cluster.py`), `other` included |
| No news | `reaction`, `roundup`, `streaming-move`, `interview-quote`, `downstream`, `coverage` (a review, box office, awards, a festival line-up), `not-film` (TV, games, people, anything not about a film), `other-no-news` |

The five existing names keep the link prompt's definitions. `other-no-news` is there because
"other" is the second-largest no-news group in Sonnet's labels. Rejected: the ticket's `tv`,
`listicle_or_opinion` and `coverage`, which give interviews and reactions no type. Rejected: one
single news type.

**D-3046.3 — Haiku 5.5 labels the training data.** It reads the headline, the dek and the day, and
answers two questions: the news value and the story type. It is shown no candidates.

- **The check comes first.** It labels the fixture. On the 499 stories with a hand label, its news
  value must agree on at least 0.80. The prompt may be revised once. If it still falls short, stop
  and ask Tom. Agreement on type is reported and not judged.
- **Then** it labels the archive and the 7,026 training stories, rule-rejected ones included.
- **A story's news value for training** is the fixture's hand label, else Sonnet's, else Haiku's.
  Its type is Haiku's, except where the fixture has a hand-labelled type or category. A story whose
  type contradicts its news value is left out of the type models' training only, and counted.
- **Haiku's labels never judge a result.** The fixture's hand labels, Sonnet's labels and Tom's
  rulings do.

Rejected: labelling the training weeks alone, which leaves the models the small data the estimates
had. Rejected: Sonnet on the archive, about $35.

**D-3046.4 — Two targets, trained on the same stories.**

- `news`: the news value, yes or no. The score is the probability of yes.
- `type`: the story type. The score is one minus the summed probability of the no-news types.

The difference between them is the answer to the ticket's question, whether types add anything that
more labels do not.

**D-3046.5 — Four models for each target, fixed now.**

1. `words`: today's recipe, TF-IDF over word unigrams and bigrams, and logistic regression.
2. `embed`: logistic regression on `BAAI/bge-small-en-v1.5` embeddings, as published.
3. `tuned`: `BAAI/bge-small-en-v1.5` fine-tuned as a classifier. 3 epochs, learning rate 2e-5,
   batch 32, 256 tokens, balanced class weights, seed 0.
4. `average`: the mean of the three scores' log-odds.

Both logistic regressions use today's settings (`C=4`, balanced). Nothing is tuned and no model is
added after seeing results. Rejected: SetFit, built for a few dozen labels and a new dependency.
Rejected: headline and URL rules as a model. `words` learns the same phrases, and the link rule's
own vetoes stay frozen (NEU-2949).

**D-3046.6 — Two positions, one loss budget.**

| Position | Where it sits | Trained on |
|---|---|---|
| `replace` | instead of today's classifier | every labelled story |
| `after-link` | after the link call, with today's classifier kept | stories whose type is not `not-film` |

- **The budget is the same:** the pipeline keeps at least 0.99 of should-publish stories. For
  `after-link` that counts what today's classifier loses too. It already loses 3 of the 405
  training stories, which leaves room for 1 more.
- **The cut-off** is the highest that keeps 0.99 on the training weeks and, separately, on the
  fixture: the lower of the two, as D-3031.10 has it.

Rejected: 0.99 for each step, about 0.983 in all, which would let `after-link` save more by losing
more. Tom chose to measure both positions over `replace` alone.

**D-3046.7 — Every score is out of fold.** Five folds: the four training weeks, and the fixture as
one. Each is scored by a model trained without it. The archive is always in training: it is older
than every training week, and holds none of the fixture's stories.

**D-3046.8 — The replay bar, judged on the training weeks.** A filter passes when its estimated
cluster cost on `skip`, over the four weeks, is at least 10% below today's classifier's.

- **The population** is NEU-3045's: stories that pass today's classifier and have a labelled film.
  A batch is one film and one `day`. For `replace`, a story today's classifier rejects and the new
  one keeps joins the population, and its cost counts against the filter.
- **The estimate** uses three costs, fixed here: $0.0077 a call, $0.0070 a story that should
  publish and $0.0037 one that should not.
- **One winner.** Of the 16 filters, the one that saves most. If others are within 2 percentage
  points of it, the simplest of them wins: `replace` before `after-link`, then `words`, `embed`,
  `tuned`, `average`, then `news` before `type`.

If none passes, the spike ends here: the doc says no, and only the labels were paid for. Rejected:
a 5% bar, worth about $0.64 a month. Rejected: 20%.

**D-3046.9 — The winner is checked once against Tom's rulings.** The winner, its cut-off and the bar
are committed first (the **freeze commit**), with the model file's SHA-256. The model is fitted on
every fold, then scores the 456 ruled stories.

- **It passes when at least 115 of the 118 should-publish stories are kept,** one fewer than today.
  For `after-link`, kept means kept by both steps.
- **A fail ends the spike** with a no.
- The doc also gives how many of the 99 no-news stories it rejects. That is reported, not judged.
- No replay of the hold-out, no model call, no `--hold-out` command, and no re-tuning afterwards.

Rejected: checking the best of each position, which is two looks. Rejected: leaving the rulings
unread, since the verdict would rest on Sonnet's labels.

**D-3046.10 — The replay.** `identity>cluster-news-skip` over 2026-11-30 to 2026-12-07, twice: with
today's out-of-fold scores, then with the winner's. The winner's decisions are written as a score
file, 0 for a rejected story and 1 for a kept one, so either position runs through `--news-scores`
unchanged. Both runs use the same database, the reply cache and `--rep 1`, so they differ only where
the filter acted, and NEU-3056's first `skip` run answers most of both.

**D-3046.11 — The ship rule, fixed before any run.** The winner is worth shipping when all three
hold, with the filter against without:

1. it finds at most one fewer true event;
2. its event F1 is at most 0.015 lower;
3. its uncached cluster cost is at least 10% lower.

Decided on unrounded figures. It is NEU-3045's and NEU-3056's rule, so the spikes compare. Any
gain in precision is reported and does not decide. Rejected: shipping on an F1 gain of 0.03 alone,
about the size of run-to-run noise.

**D-3046.12 — Spend is capped at $10** for this ticket, apart from NEU-3031's $120. If the next step
would pass it, stop and ask Tom.

| Use | Estimate |
|---|---|
| Haiku on the fixture, twice at most | $0.20 |
| Haiku on the archive and the training weeks | $2 to $3 |
| Two replays | up to $3.60, less what the cache answers |

After the first 1,000 archive stories the labeller projects its whole spend, and stops if that is
over $4.

**D-3046.13 — Nothing under `src/upmovies/` or `ml/src/ml_serve/` changes.** The work is in
`scripts/`, `ml/src/spike_ml/`, their tests and the measurement doc. `ml/` gains no dependency.

**D-3046.14 — The baseline is `skip`, not production's prompt.** D-3046.8's bar and D-3046.11's rule
both compare a filter on `skip` with `skip` alone. NEU-3058 will probably ship before any filter
could, and a filter removes mostly the stories `skip` already makes cheaper. Against production's
prompt it could pass on savings that are already made. Rejected: production's prompt, the baseline
this file first had. If NEU-3058 is dropped before this spike runs, ask Tom which baseline to use.

## What is built

- **`scripts/spike_label.py`**: a `types` command. It writes one line per story, `{"url",
  "production_news", "type"}`, and resumes, caps and records its calls as the other commands do. A
  reply with an unknown type gives the story no label, and it is asked again on the next run.
- **`ml/src/spike_ml`**
  - `contract.py`: the story-type labels join the file contract.
  - A `types` command: reads the fixture, the training weeks, the archive, their labels and the
    bge-small vectors. For each target, model and training population it writes out-of-fold scores,
    and macro F1 and per-type precision and recall for the `type` models.
  - It saves a model fitted on every fold, and `apply` can score new rows with it.
- **`scripts/spike_filter.py`** (new), importing no ML library:
  - `measure`: the cut-offs, every filter's figures, the bar and the winner.
  - `rulings`: D-3046.9, from a frozen settings file. It refuses to run if that file differs from
    the committed one.
  - `scores`: the winner's decisions as a replay score file.
- **`scripts/spike_score.py`**: a `filter` subcommand. It takes the two runs, the labels and the
  events, and prints every replay figure and the ship rule's verdict.

## What is reported

`docs/measurements/<date>-neu-3046-story-types.md`, in the shape of NEU-3039's:

- **Outcome.** Yes or no, by D-3046.8, D-3046.9 and D-3046.11, and whether types beat the plain
  news value.
- **The label check:** agreement on news value and on type, for each prompt tried.
- **The labels:** stories per type, by source, and how many were left out as contradictory.
- **The type models:** macro F1, and precision and recall per type, on the training weeks and the
  fixture. The training weeks' types are Haiku's own, so the fixture's hand labels are the better
  guide.
- **The filters:** for all 16, the cut-off, should-publish stories kept, no-news stories rejected,
  stories and calls removed, and the estimated saving. Also today's classifier's row, and each
  filter's kept share when the cut-off is picked on three weeks and read on the fourth.
- **The losses:** the should-publish stories the winner rejects, by type, with a few headlines.
- **The rulings check,** if it ran: the freeze commit and both counts.
- **The replay,** if it ran: event precision, recall and F1, true events found, stories and calls
  removed, and cluster cost, with and without. Projected monthly cost is $12.79 times the ratio of
  the two uncached cluster costs, plus $0.18 for the other stages.
- **The saving on production's prompt,** estimated for the winner, so it can be read beside
  NEU-3045's and NEU-3056's. Reported, not judged.
- **Spend, commands and approximations.**

## The sequence

`spike-data/` and `replays/` are gitignored and live in the main checkout. Run from there, or copy
the inputs in.

1. Build and test the tooling.
2. Check the Anthropic key is the funded account's. Label the fixture and read the check.
3. Label the archive and the training weeks.
4. Embed all three row files. Train and score every fold. The fine-tunes run on the host's GPU, one
   at a time with no other GPU job, launched with `nohup`.
5. Run `spike_filter.py measure`. If nothing passes, write the doc and stop.
6. Commit the frozen settings file. This is the freeze commit.
7. Score the ruled stories from `spike-data/holdout/window.jsonl` with the saved model. Run
   `rulings` once. If it fails, write the doc and stop.
8. Copy NEU-3056's cluster cache, `replays/cache/cluster.jsonl` in the worktree that ran it
   (`signup-form-access-control-7de995`), beside this ticket's. If it is gone, the run without the
   filter costs about $1.80. Replay without the filter, then with it. Run no `task db:refresh`
   between the two, and no other daily replay of `identity>cluster-news-skip`: the scratch database
   is named by arrangement and cadence.
9. Write the doc. If it is a yes, open the follow-up ticket and name it in the doc.

## Tests

With no model call. In `tests/unit/scripts/`:

- the `types` labeller's file: one line per story in the contract's shape; an unknown type or a
  story the reply leaves out gives no line; a second run asks only for what is missing;
- the label precedence: hand, then Sonnet, then Haiku, and a contradictory type is left out;
- the cut-off keeps 0.99 on both populations, and for `after-link` counts today's losses;
- the cost estimate: a batch that loses every story saves the call, one that loses some saves only
  the stories, and a story `replace` lets back in adds cost;
- the winner: the 10% bar at and either side, and the order among filters within 2 points;
- the rulings check at 115 and 114 kept, and its refusal of a settings file that is not the
  committed one;
- the ship rule at and either side of each limit;
- the score file puts every rejected story under 0.05117 and every kept one over it.

In `ml/tests/`:

- the story-type labels' file contract, read and written;
- no fold's model sees its own stories, and the archive is in every fold;
- the `type` score is one minus the no-news probabilities;
- the command's output shape, with a stub encoder in place of the fine-tune.

## Acceptance criteria

Each is checked in one sitting, from committed files or one command.

| Criterion | How it is verified |
|---|---|
| The doc gives Haiku's agreement with the fixture's hand labels, at or over 0.80 or with Tom's ruling | Read the doc |
| The doc gives macro F1 and per-type precision for each `type` model, and the labelling spend | The `types` command's report reproduces them |
| The doc gives every filter's kept share and estimated saving, and says whether types beat the plain news value | `spike_filter.py measure` reproduces the table |
| The doc says whether D-3046.8's bar was met, and names the winner if so | Same command |
| If the rulings were read, the doc names the freeze commit and gives the kept count of 118 | `git log` shows the freeze commit before the doc's, and `spike_filter.py rulings` reproduces the figures |
| If a replay ran, the doc gives event F1, events found and projected monthly cost with and without | `spike_score.py filter` on the two runs reproduces them |
| The doc applies D-3046.11 and says whether to ship | Read it against this file, committed before the runs |
| If it says to ship, a follow-up ticket exists and the doc names it | Open the ticket |
| Spend is at most $10, or Tom raised it | The doc's spend table against the `.calls.jsonl` files and each `summary.json` |
| No hold-out replay was made | `grep -n -- '--hold-out'` on the new doc finds no command |
| Production code is untouched | `git diff main --stat -- src/upmovies ml/src/ml_serve ml/models.toml ml/pyproject.toml ml/uv.lock` is empty |
| The suites pass | `task test`, `task lint`, `task typecheck` and `task ml:test` |

**No criterion waits.** A replay stands in for a week of runs, so nothing needs a soak or a
validation ticket.

## Manual steps

- **Only if Haiku misses 0.80 twice, or the cap would be passed:** Tom decides whether to go on.
- **Merging redeploys the inference service.** The `backlotter-ml` resource watches `ml/**`, so this
  PR restarts it with the same models. Merge when no link run is live, then check `/health`.

## If the rule says to ship

The follow-up ticket inherits these, which this spike does not settle:

- **NEU-3048 closes first.** It validates seven nightly runs of the arrangement this changes.
- **A `replace` winner is close to a model swap:** a file copy and a change to `ml/models.toml`. A
  `type` or an encoder model also needs loading code in the inference service.
- **An `after-link` winner is a new step,** and needs an ADR that amends ADR-0035.
- **Classifier health** expects a rejection share between 0.30 and 0.80. A stricter filter may need
  new limits.
- **Memory.** The service peaked at 2,069 MB of its 4 GB. An encoder adds to that.
- **NEU-3058 ships first.** The saving was measured on its prompt.
- **NEU-3057 changes the cadence.** Hourly runs probably raise the saving. If it has shipped, decide
  on the saving that is left.
- **NEU-3045's matching** failed on reaction pieces. With them filtered out it could be measured
  again, as a new spike.

## Changes from the ticket

- The aim is the cluster call's cost, not the link call's queue (D-3046.1).
- The ranker feature is dropped, and so are its recall figures.
- The type is not added as a feature to today's classifier. A type model is compared with a plain
  news-value model on the same labels (D-3046.4).
- The no-news types are production's five names and three more (D-3046.2).
- Types come from Haiku, not from the true events, which have none. The archive is labelled too, so
  training data reaches back to 2026-06-27 (D-3046.3).
- A fine-tuned encoder replaces SetFit, and the rules model is dropped (D-3046.5).
- Both positions are measured, under one loss budget (D-3046.6).
- The rulings are read for one check of one filter, with no replay (D-3046.9).
- The baseline is NEU-3056's `skip` prompt (D-3046.14).
- A label check, a ship rule and a $10 cap are added. The ticket's cap was $3, for labels alone.
- `spike_score.py filter` replaces `replay` as the command that reproduces the replay's figures.

## Out of scope

- Any change to production code, to a prompt, or to the cluster call's event types.
- Extending the link rule's headline vetoes, which are frozen (NEU-2949).
- Running the typed cluster rules (`stale-stage`, singular-beat dedup) on a predicted type.
- A Claude call for each story in production. `gate>link-haiku` was one, and failed the adoption
  rule on recall (NEU-3038).
- Replaying the hold-out.
- Near-duplicate matching on filtered stories, the extraction cost (NEU-3056) and the cadence
  (NEU-3040).

## Known approximations

NEU-3031's replay approximations apply. These are added:

- **The should-publish labels are Sonnet 5.5's,** and it missed its accuracy bar on the fixture
  (NEU-3037). A filter may be marked down for rejecting a story Sonnet mislabelled.
- **The cut-off is read on the scores it is judged on.** 0.99 survival on the training weeks holds
  by construction. The figure picked on three weeks and read on the fourth, and the rulings, are
  the real tests.
- **The winner is the best of 16,** so its training-week figure flatters it. The rulings check and
  the replay each look at one filter only.
- **The cost estimate reads the labels,** not what the cluster call would drop. The two agree on the
  saved week: 34% for a perfect filter either way.
- **The training population is built from labels, not link verdicts,** as in NEU-3045.
- **The saved model is fitted on more stories than any fold's,** but keeps the folds' cut-off, as
  today's classifier does.
- **The budget is small.** 0.99 of 405 is 4 stories, and one story moves a cut-off.
- **One run each, on one small week.** 69 true events, and one is worth 0.014 of recall.
