# NEU-3012 — Benchmark link, cluster and summarize on Claude against DeepInfra on back data

**Ticket:** NEU-3012 · **Story:** NEU-3010 · **Blocked by:** NEU-3011 (merged) ·
**Blocks:** NEU-3013 (routing) ·
**ADRs:** `../adr/0012-production-runs-on-deepinfra.md`

Written by `/personal:planit NEU-3012` on 2026-12-12. The ticket says what to build. This file
settles what it left open and corrects four things it did not know. Where this file and the
ticket's Definition of done differ, this file governs.

## Problem

There is no like-for-like quality number for the DeepInfra models and the current Claude
models on link, cluster and summarize, and the cost of a switch is known only as a re-pricing
of DeepSeek token counts. The three validators that could give the number open
`AnthropicClient` directly and refuse any other provider.

## Facts checked on 2026-12-12

- **The ticket's replay command exits before any call.** `--candidate joining` refuses to run
  because the `joining` wording shipped and is now `_INSTRUCTIONS`
  (`scripts/replay_cluster_casting_rule.py`, `_joining_instructions`). Today's prompt is the
  `old` wording.
- **The cluster prompt has not changed since the committed DeepSeek replies.** There is no
  commit to `src/upmovies/link/cluster.py` after NEU-2778, and `CLUSTER_PROMPT_VERSION` is 4.
  The `new` replies in `docs/measurements/2026-12-03-neu-2778-replies.jsonl.gz` answer today's
  prompt.
- **The replay payloads were never committed, and regenerating them gives 118 rows, not 95.**
  Section E of `docs/measurements/2026-12-03-neu-2741-queries.sql`, run against the local copy
  (last ingest run 2026-12-11), also returns 23 decisions made after 2026-11-13. They have no
  row in `2026-12-03-neu-2741-decisions.csv`, and `_load_cases` exits on the first one. All 95
  labelled keys are present.
- **Today's 95 payloads are the ones the committed replies answered, as far as the scorer
  reads them.** Scoring `2026-12-03-neu-2778-replies.jsonl.gz` against them reproduces the
  12-03 doc exactly: later signings re-routed 31, 31, 32; continuation calls re-routed 2, 1, 1;
  new-event attaches re-routed 19, 21, 23. Counted by D-3012.6, those DeepSeek V4-Pro runs
  read 34, 32, 32 of 37 later signings ending as a new casting event and 18, 19, 18 of 24
  continuation calls ending attached. That is the size of the bar, not the bar: the bar is the
  arm run on the day.
- **NEU-2778's headline numbers came from `scripts/score_cluster_casting_reroute.py`**, not
  from the replay script's grouping counts.
- **The validators keep nothing they would need.** Each discards its `CallLog` and writes no
  replies. `validate_clustering.py` calls `client.complete`, so it never stamps `parse_ok`.
- **The fixtures are small on two stages.** Cluster: 20 films and 36 labelled stories, and 33
  of the 35 within-film pairs are the same event, so `validate_clustering.py` punishes a model
  that splits and cannot see one that over-merges. Summarize: 4 cases.
- **Every stage's stable prefix caches on all three current models**, and the adapter records
  the write. Two real calls per model and stage, the first with a prefix nobody had sent: link
  about 2,890 Claude tokens, cluster about 3,660, summarize about 1,440. Each was written on
  the first call and read on the second. The zero cache writes in NEU-3011's probe output were
  a cache its sizing run had warmed.
- **Production's calls come in bunches.** In the 30 days to 2026-12-11 (local copy of
  `ingest.llm_call`), 745 of 776 link calls, 491 of 523 cluster calls and 155 of 184 summarize
  calls followed the previous call of the same stage within 5 minutes, which is the lifetime
  of Claude's default cache.
- **The Console figure is already recorded.** tvbf's NEU-3016 paragraph
  (`.claude/docs/patterns-recommendations.md` in `neuroticsasquat-ch/tvbf`) gives $175 a month
  left of the $200 allowance after sundayspin.fm, over the 30 days to 2026-12-12. It also
  records tvbf's choice, Opus 5.5 at $4.36 per user per year synchronous, which is $0.36 per
  user per month.
- **The dev container has both keys.** `ANTHROPIC_API_KEY` and `DEEPINFRA_API_KEY` are set in
  the local `.env`.

## Decisions

**D-3012.1 — The three validators take an arm.** `--provider` and `--model`, given together.
With both, the script resolves the stage through `Gateway(settings, overrides={stage:
provider})` and passes `model` to the stage's call, as `replay_cluster_casting_rule.py` does.
With neither, it behaves as today: `require_anthropic_stage` announces the configured pair or
refuses. One without the other exits with status 2. So does a provider the registry does not
know, and a pair `rates_for` does not price. Every run prints `provider=… model=… effort=…`
as its first line on stdout, where effort is the stage's configured effort or `unset`.

The resolver is one function in `upmovies/llm/offline.py`, beside `require_anthropic_stage`.
That module's docstring says why helpers for these scripts live there.

**D-3012.2 — Each validator keeps its calls and can write them.** Each run holds one
`CallLog`. Two new arguments on all three scripts:

- `--repeats N`, default 1. The script scores the fixture N times and prints each run's report
  under `=== run k ===`.
- `--raw PATH`, gzipped when the name ends `.gz`. One JSON line per call: `run`, the call's
  position, the fixture keys it covered (story URLs for link, the film's TMDB id for cluster,
  the case name for summarize), `ok`, `error_type`, `parse_ok`, `truncated`, `latency_ms`,
  `attempts`, the four usage counts, `thinking_tokens`, `cost_usd` and `text`. Prompts are not
  written. They are feed text, and the earlier replays did not commit them either.

After each run's quality report the script prints a call summary: calls, failed calls,
`parse_ok` rate, `truncated` rate, p50 and p95 latency, tokens (uncached input, cache read,
cache write, output, thinking) and cost. Cost is the sum of `price()` per call, because Haiku
5.5 chooses its rate card per request. Percentiles are nearest-rank over the calls that
returned. The summary is one function in `upmovies/llm/offline.py`, used by all four scripts.

`parse_ok` is stamped the way production stamps it:

- link already is, inside `link_retrieval_story_batch`;
- `validate_summaries.py` calls `summarize_event`, which stamps it;
- `validate_clustering.py` calls `complete_call` and stamps `parse_cluster_groups(...) is not
  None`.

`validate_clustering.py` gains `--run-date`, default today, so two arms run either side of
midnight send the same prompt.

**D-3012.3 — A failed call counts against the arm, and the run stands.** A call that fails
after retries (an API error, or a `RefusalError`) is caught per call. It counts as not parsed
in the `parse_ok` rate, and its stories score as unlinked, ungrouped or failed, which is what
production would publish. A run is repeated only when the script could not finish, never
because of its score. The doc lists every run that was repeated and why.

**D-3012.4 — The summarize judge is fixed and explicit.** `validate_summaries.py` gains
`--judge-provider` and `--judge-model`. With neither, the judge is the configured cluster
pair, as today. The benchmark passes `anthropic` and `claude-opus-5-5` for every arm. Judge
calls go in their own `CallLog`: they are not in the arm's call summary, and their cost is
printed on its own line. A judge reply that does not parse is asked again, up to three times.
If it still does not parse, the script exits and that run is repeated.

**D-3012.5 — The replay sends today's prompt to every arm, on one payload file, on one day.**

- `replay_cluster_casting_rule.py` builds only the wordings it was asked for, so
  `--wordings old` runs whatever `--candidate` says.
- `_load_cases` takes `labelled_only`. Both the replay script and the scorer gain
  `--labelled-only`, which drops a payload with no row in the decisions CSV and prints how
  many were dropped. Without it, both exit as today.
- The replay's `--raw` rows gain the call fields of D-3012.2. `_read_raw` ignores them, so the
  scorer reads old and new files alike. The script prints the call summary per run.
- The DeepSeek V4-Pro arm is run again today, on the same file as the Claude arms. The
  committed 12-03 replies are a check on the payloads, not the baseline (step 2 of the run).

Rejected: reusing the committed DeepSeek replies as the baseline, as the ticket says. Nothing
shows that payloads regenerated from a database four weeks newer are the ones those replies
answered, and running the arm again costs about $0.78.

**D-3012.6 — The replay is judged by where each decision ends, after the re-route check.**
The scorer is run as NEU-2778 ran it, `--wording old --joining --stage
docs/measurements/2026-12-03-neu-2778-film-stage.jsonl --cast
docs/measurements/2026-12-03-neu-2744-decision-cast.jsonl`. It prints two more lines per run:

- **later signings ending as a new casting event**, of 37: verdict `rerouted` or
  `model-new-casting`;
- **continuation calls ending attached**, of 24: verdict `kept` or `stale-kept`.

New-event outcomes (32), the re-routed counts as NEU-2778 gave them, mention yield and the
replay script's grouping counts go in the table and are not judged.

Rejected: NEU-2778's re-routed counts as they are. A model that forms the new casting event
itself is right, and scores lower on a count of re-routes. A `model-new-casting` on a film
whose casting beats are stale would be rejected by the create branch. That is four decisions,
the same four for every arm, and the doc says so.

**D-3012.7 — The pass rule, fixed before any run.** A candidate passes a stage when, on every
judged number below, its lowest of three runs is no lower than the production pair's lowest of
three runs. Numbers are compared as the scripts print them, and a tie passes.

| Stage | Script | Judged numbers |
|---|---|---|
| link | `validate_linking.py` | link F1, link precision, news-value precision, `parse_ok` rate |
| cluster | `validate_clustering.py` | purity, pairwise F1, `parse_ok` rate |
| cluster | the replay and its scorer | later signings ending as a new casting event, continuation calls ending attached, `parse_ok` rate |
| summarize | `validate_summaries.py` | cases passed of 4, `parse_ok` rate |

Cluster passes only when both scripts pass. Link recall, news-value recall, leaks by category,
`event_type` agreement, `truncated` rate, latency and cost are reported and not judged. A
model may trade a little recall for precision. Every judged number is one more chance for an
equally good model to fail on noise, which is why the list is short.

Retrieval coverage and the candidate tallies do not depend on the model. If they differ
between two link arms, the catalog changed between them: stop, and run both arms again.

**D-3012.8 — Arms, effort and order.**

| Stage | Production pair | Cheaper candidate | Dearer candidate |
|---|---|---|---|
| link | `deepinfra` / `deepseek-ai/DeepSeek-V4-Flash` | `claude-haiku-5-5` | `claude-sonnet-5-5` |
| cluster | `deepinfra` / `deepseek-ai/DeepSeek-V4-Pro` | `claude-sonnet-5-5` | `claude-opus-5-5` |
| summarize | `deepinfra` / `deepseek-ai/DeepSeek-V4-Flash` | `claude-haiku-5-5` | `claude-sonnet-5-5` |

- **Effort is unset on every Claude arm**: each model's default, `medium` on Haiku 5.5 and
  Opus 5.5 and `high` on Sonnet 5.5. It is what NEU-3013 would ship with the `*_EFFORT`
  variables left empty, and it is inside the headroom NEU-3011 measured. Before the first run,
  confirm the container's four `*_EFFORT` variables are empty.
- **Cheapest first, stop at a pass.** Per stage, run the production pair and the cheaper
  candidate. Run the dearer candidate only if the cheaper one failed. The cheapest passing
  candidate is the stage's choice, so the dearer arm could not change it. The doc names any
  arm that was not run and says why.
- **Link runs at production's values**: `--batch-size 10`, and the threshold, limit and floor
  that `docker-compose.prod.yml` falls back to. The doc carries each run's header line.
- **Spend cap: $60 on the Anthropic key.** Add up the cost lines after each arm. Do not start
  an arm that would take the total past $60 without Tom's say-so. Expected spend is about $10
  if both cheaper candidates pass and about $57 if both dearer arms are needed. Link on Sonnet
  5.5 is about $37 of that.

**D-3012.9 — The monthly projection scales production's own tokens, with caching measured and
bounded.** The ticket's method, call counts times the benchmark's tokens per call, is replaced.
The fixture's calls are not production's shape: `validate_clustering.py` sends no existing
events, and summarize has four synthetic cases.

Per stage, for the chosen model, from the 30 days of `ingest.llm_call` up to the local copy's
last ingest run:

- `T`, the month's input on Claude: production's input tokens, cached and uncached together,
  times the ratio of the candidate's total input to the production arm's total input on the
  same benchmark prompts.
- `O`, the month's output: production's output tokens times the same ratio for output,
  thinking included.
- The ratios come from `validate_linking.py` for link, from the replay for cluster (its
  payloads are production's) and from `validate_summaries.py` for summarize.
- `C`, tokens read from cache: the number of production calls that followed the previous call
  of that stage within 5 minutes, times the stage's prefix in Claude tokens (the cache-read
  count of a warm benchmark call). `W`, tokens written: the remaining calls times the same
  prefix.

Two figures per stage:

- **measured**: `(T − C − W)` at the input rate, `C` at the cache-read rate, `W` at the
  cache-write rate, `O` at the output rate;
- **no caching**: `T` at the input rate, `O` at the output rate.

For Haiku 5.5, also give the largest production link prompt times the input ratio. If it is
over 100,000 tokens, price the calls that would be over it on the long-prompt card and say how
many there were.

The sum of the no-caching figures for the chosen mix is compared with **$139 a month**: the
$175 left after sundayspin.fm (30 days to 2026-12-12, from tvbf's NEU-3016 paragraph), less
$36 for a planning figure of 100 tvbf users on Opus 5.5 at $0.36 each. tvbf has not switched;
the $36 is headroom, and the doc says so. Resolve is not benchmarked and stays on DeepInfra.
Its 30-day cost is one line.

Rejected: reading the Console again on the day. The figure was read today and is recorded with
its date.

## The run

In the dev container, by whoever implements, in one sitting. No `task db:refresh` between the
first run and the last. All paths below are under `docs/measurements/`, and `<day>` is the run
date.

1. **Payloads.** Run Section E of `2026-12-03-neu-2741-queries.sql` against the local copy
   into a payload file. It is not committed. Record its line count and SHA-256 in the doc.
2. **Payload check.** Score the committed `2026-12-03-neu-2778-replies.jsonl.gz` with
   `--wording new --joining --stage … --labelled-only` on that file. Later signings re-routed
   must read 31, 31, 32 and continuation calls re-routed 2, 1, 1, as the 12-03 doc has them.
   If not, the payloads have moved: stop and record what differs.
3. **Link.** `validate_linking.py --provider … --model … --repeats 3 --raw …` for the
   production pair, then Haiku 5.5. Apply D-3012.7. Sonnet 5.5 only on a fail.
4. **Cluster.** `validate_clustering.py` with the same arguments, and
   `replay_cluster_casting_rule.py --wordings old --repeats 3 --labelled-only --raw …` with
   the scorer after it, for the production pair, then Sonnet 5.5. Opus 5.5 only on a fail.
5. **Summarize.** `validate_summaries.py --repeats 3 --judge-provider anthropic --judge-model
   claude-opus-5-5 --raw …` for the production pair, then Haiku 5.5. Sonnet 5.5 only on a
   fail.
6. **Projection.** Run the 30-day queries, compute D-3012.9, and commit the SQL beside the doc
   as `<day>-neu-3012-queries.sql`.

## The measurement doc

`<day>-neu-3012-claude-benchmark.md`, in the shape of
`2026-12-03-neu-2778-joining-replay.md`. In this order:

1. What was run: the date, the local copy's last ingest run, the payload file's line count and
   hash, the payload check's result, and total spend per provider.
2. The pass rule, as D-3012.7 states it.
3. One table per stage, one row per run of each arm that ran: the judged numbers, the reported
   ones, failed calls, `parse_ok` and `truncated` rates, p50 and p95 latency, tokens and cost.
   Then the verdict per candidate and the stage's choice, or that no candidate passed.
4. The projection: both figures per stage for the chosen mix, the ratios behind them, the
   total beside $139, and how that figure was reached.
5. What the benchmark does not cover: resolve; over-merging outside the 95 replayed decisions;
   summarize beyond four cases; any effort other than the default; production's rule
   rejections, which keep some stories from the model that the fixture sends.

Committed beside it: one `<day>-neu-3012-<stage>-<arm>.jsonl.gz` per validator arm, and for the
replay one replies file and one scorer CSV per arm.

## Tests

Unit, no network:

- `tests/unit/llm/test_offline.py`: the resolver returns the given pair; with neither argument
  it announces an Anthropic stage and refuses another, as today; one argument alone, an unknown
  provider and an unpriced pair each exit with status 2. The call summary: a failed call counts
  as not parsed; p50 and p95 over the calls that returned; cost summed per call, shown with one
  Haiku 5.5 call over the long-prompt threshold and one under.
- `tests/unit/scripts/test_validate_linking.py`: a batch whose call fails leaves its stories
  unlinked, the run finishes, and the summary counts one failed call. `--repeats 2` scores
  twice with fresh `Story` objects. The raw file has one line per call with the fields of
  D-3012.2.
- `tests/unit/scripts/`, new: `validate_clustering` stamps `parse_ok` false on a reply
  `parse_cluster_groups` rejects. `validate_summaries` keeps judge calls out of the arm's
  summary and asks an unparseable judge again. The replay runs `--wordings old` while the
  `joining` candidate refuses to build, and `--labelled-only` drops an unlabelled payload where
  the default exits. The scorer's two end-outcome lines count `rerouted` and
  `model-new-casting` for a later signing, and `kept` and `stale-kept` for a continuation.

## Acceptance criteria

Each is checked in one sitting. Nothing waits on a schedule: every run is started by hand.

1. `python scripts/validate_linking.py --provider deepinfra --model
   deepseek-ai/DeepSeek-V4-Flash` runs to the end and prints its metrics and call summary under
   a `provider=… model=… effort=…` line. The same holds for `validate_clustering.py` and
   `validate_summaries.py`. *Verified by:* the benchmark runs themselves.
2. With no `--provider`, each of the three scripts behaves as before. *Verified by:* the
   resolver tests in `tests/unit/llm/test_offline.py`.
3. The payload check reproduces the 12-03 counts, or the doc records why the replay was not
   run. *Verified by:* step 2 of the run, quoted in the doc.
4. The doc has one table per stage with three runs for each arm that ran, and names each arm
   that did not run with the reason. *Verified by:* reading the doc against D-3012.8.
5. The doc states the pass rule, then a verdict per candidate and a chosen model per stage, or
   that no candidate passed. *Verified by:* recomputing one verdict from its table.
6. The doc gives both projected monthly figures per stage, and the no-caching total beside
   $139 with that figure's source and date. *Verified by:* running the committed SQL and
   redoing one stage's arithmetic.
7. The raw replies of every run are committed beside the doc. *Verified by:* `--rescore` on a
   replay file reproduces its CSV, and each validator file has as many lines as its three
   summaries' calls.
8. `task test`, `task lint` and `task typecheck` pass. *Verified by:* the pre-commit hook.

## Manual steps

None for Tom. The implementer runs the benchmark in the dev container before the PR is opened
and stops at the $60 cap. Nothing after merge: no migration, and no production setting
changes.

## Out of scope

- Resolve. It has no labelled set and its payloads are not stored.
- New labels, prompt changes to suit Claude, and any change to production routing. NEU-3013
  decides routing and writes the ADR.
- An effort sweep. If a default-effort arm passes, whether `low` also passes is unmeasured.
- The Batch API, a `--provider` axis on `diagnose_linking.py` or
  `validate_clustering_overmerge.py`, and a rescore mode for the three validators.
- Reading the 23 decisions made after 2026-11-13 into the labelled set.
- No validation ticket: every criterion above is checked in one sitting.
- `CONTEXT.md` and the ADRs are unchanged. The terms here (arm, pass rule) are this
  measurement's, not the domain's.
