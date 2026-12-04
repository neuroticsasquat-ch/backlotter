# Retrieval health replaces the cache read/write ratio guardrail

**Status:** accepted — implementation tracked in *backlotter: Entity-Linking Candidate Retrieval* (M2, M4)

> **Partly superseded (2026-10-17) by ADR-0025.** The deferred alternative "wire Sentry into
> `pipeline_run`" is now built, for crashes only: one event per crashed run, never one per failed
> item. Its `capture_message`-on-breach half stays rejected — see ADR-0025. The rest of this ADR
> stands.

## Context

The *backlotter: Entity-Linking Candidate Retrieval* project brief mandates one specific piece
of instrumentation: *"Add monitoring on the cache read/write ratio, alerting below ~5."* It was
moved onto this project from *backlotter: LLM Provider Gateway* on 2026-08-05 precisely so the
alerting would live where the risk lives. This ADR records why it is nonetheless not being
built, so a dropped requirement is traceable rather than merely absent.

The alert guards a real historical failure. Batch-mode runs inverted the ratio badly — 0.04 on
2026-07-13, 0.12 on 2026-07-15, wasting ~$10.02 of a $13.57 day on cache writes that expired
before being read. Standard mode currently holds 12–18x only because a run completes inside the
5-minute ephemeral cache TTL, and the brief correctly identifies the exposure: more titles →
more stories → more calls → a longer run → the cache drops mid-run.

Two facts remove the risk rather than mitigate it.

**`link` is the only stage that caches.** `llm/client.py:19-21` records the per-stage position:
`link` caches iff `instructions + roster` clears Haiku 4.5's 4096-token floor; `cluster` and
`summarize` use plain blocks and do not cache; `source_judge` uses none. Deleting the roster
prefix leaves a ~1.5k-token instruction block, below every floor. **After cutover, backlotter
does no prompt caching anywhere**, and the ratio is undefined rather than merely healthy.

**The risk window never opens.** The TTL exposure arrives with the catalog expansion, but
*backlotter: Undated Film Discovery* is blocked on this project. The expansion cannot land
before the prefix it would stress is deleted. An alert built now would guard an interval in
which its failure mode is unreachable, then measure a metric that no longer exists.

Meanwhile this design introduces a new failure that nothing currently watches. As the catalog
grows and titles collide, the zero-candidate rate drifts upward and stories are rejected with
no model ever seeing them (ADR-0009) — in a lossy stage, permanently. From the outside that is
indistinguishable from a quiet news day.

## Decision

Do not build cache read/write ratio alerting. Build **retrieval-health** alerting in its place:
zero-candidate rate, candidate-cap saturation rate, and mean candidates per story.

Delivery is two-tier, reusing what exists rather than adding infrastructure:

- **Hard breach** — a zero-candidate rate past threshold finalizes the run `failed`, which
  makes `run_daily` abort and ping the healthchecks.io deadman `/fail`. Subject to a
  minimum-denominator rule, mirroring `total_failure_error`'s existing refusal to let one bad
  item on an empty backlog fail the chain daily.
- **Soft signal** — drift below that threshold is recorded per run and surfaced on
  `/admin/runs` for inspection.

> **Amended 2026-08-11 (NEU-1088): the soft tier gains a threshold.** As delivered, "soft
> signal" meant *recorded and visible* — cap saturation had no threshold at all, and only the
> zero-candidate rate was ever compared against one. That gap did exactly what this ADR was
> written to prevent, one metric over: after the directors tranche, saturation went 0% → 7.9%
> in three days and nothing raised a hand. It was found by querying production by hand.
>
> The soft tier is now a **soft breach**: a saturation rate above
> `LINK_RETRIEVAL_SATURATION_WARN_RATE` sets `soft_breach` on the run's health row and names
> itself in the run's `detail` line. **It does not fail the run.** That is the doctrine this
> ADR already implies, stated outright — the hard tier catches collapse, the soft tier catches
> drift, and rising saturation is drift by definition: the signal that says *retune*, not
> *outage*. `run_daily` is fail-fast, so a hard tier on saturation would publish no summaries
> at all on a day when nothing was actually broken.
>
> Two-tier now means two *thresholds*, not one threshold and one dashboard.
>
> The same ticket tightened the hard tier's ceiling from 25% to 10%. The reasoning is the
> asymmetry this ADR's own framing depends on: the ceiling has to sit below what a mis-set T
> would produce or it cannot catch the failure named above, and that margin decays without
> anyone touching it, because zero-candidate rates fall as the catalog grows. See design spec
> §5.13.

> **Amended 2026-12-04 (NEU-2742): the warn rate moves to 0.18, and the hard ceiling has gone
> slack.** The cast tranche breached the soft tier on every one of 91 runs at the old 5%, which
> turned it into noise. It is re-derived by the same rule as before, ~2.7x the saturation floor
> at the chosen K (6.7% at K=119), so it fires again only on real drift. The same grids show
> saturation is a weak proxy for loss: 60% of stories saturated at K=47 while about 1% of picks
> sat past the cap. A breach schedules a retune; it does not measure lost links.
>
> The decay the previous amendment warned of has run its course: T=0.6 now produces 2.3%
> zero-candidate and T=1.0 4.1%, so the 10% ceiling catches only an outright index failure,
> not a mis-set T. The ceiling is **held** at 0.10, because lowering it near 2% would let one
> story in a 50-story run abort the daily chain. A mis-set T shows far more clearly as a
> collapsed mean candidate set (61.8 → 6.7), so catching it is a new guard, not a new constant,
> and is left as a follow-up (closed by NEU-2780, below). See design spec §5.15.

> **Amended 2026-12-04 (NEU-2779): the warn rate moves to 0.75, and the 2.7x rule is retired.**
> Placeholder titles now rank first among tied scores, which brought every pick back inside
> K=47, so K went back to 47. At K=47 saturation is ~60% by design: the cap discards floor-tie
> matches that the tie-break sorts behind the picks. No 2.7x margin exists over a 60%
> floor, so the tier is now a drift alarm set above the readings (59.8–63.9% across the four
> windows), firing once the floor block outgrows three quarters of stories. As the previous
> amendment said, a breach does not measure lost links; the pick-rank tail
> `scripts/tune_retrieval.py` prints does. See design spec §5.16.

> **Amended 2026-12-04 (NEU-2780): the hard tier gains a mean-candidate floor.** A run now also
> finalizes `failed` when its mean offered set falls under `LINK_RETRIEVAL_MIN_MEAN_CANDIDATES`
> (20), and the error names which check fired. This is the follow-up NEU-2742 left: the
> zero-candidate ceiling stays, for an index that broke outright, and the floor catches what
> the ceiling can no longer see, a mis-set T. T=0.6 leaves 97.7% of stories with *some*
> candidate but cuts the mean from 61.8 to 6.7 (uncapped, NEU-2742's current-traffic grid).
>
> Calibrated against recorded runs, not the grid alone: all 110 runs with 50+ stories from
> 2026-08-17 to 2026-12-04 recorded a mean of 36.3–42.4 in `ingest.run_retrieval_health`. 20
> is about half the lowest of them and three times T=0.6's mean. It shares the tier's
> minimum-denominator rule, and 0 disarms it from env as 1.0 does the ceiling.
>
> Its decay runs the opposite way from the ceiling's: a mis-set T's mean *rises* as the catalog
> grows, so each T/K pass re-measures the margin above it. The healthy side is held up by K,
> since a capped mean cannot exceed K, so lowering K below about 25 trips the floor; the two
> move together. Lowering the ceiling to ~2% was rejected: it sits 0.3pp under the rate it
> must catch, and one zero-candidate story in a 50-story run is already 2%.

## Considered alternatives

- **Build both, retiring the cache alert at cutover.** Rejected: an alert with a known expiry
  date, guarding a window in which its failure mode cannot occur.
- **Cache-ratio alerting only, as briefed.** Rejected: it would leave silent over-rejection —
  the failure this design actually creates — unmonitored on the far side of cutover.
- **Wire Sentry into `pipeline_run` and `capture_message` on breach.** Not rejected on merit.
  Sentry is initialized only in the FastAPI app (`main.py`), so the scheduled pipeline reports
  to nothing today, and closing that gap is worthwhile — but it is scope this project did not
  ask for. Left for *backlotter: Maintenance*.
- **Admin surface only, no automated alert.** Rejected: it relies on someone looking, and the
  failure mode is specifically one that looks like nothing happening.

## Consequences

- Prompt caching leaves the codebase entirely. The *LLM Provider Gateway* spec anticipated this
  and called it **"a success, not a failure"** — its provider-neutral caching contract is kept
  regardless, and is expected to be inert.
- Failing a run on a *rate* is a departure from `StageCounts`' deliberately narrow
  "produced nothing at all" rule. It is scoped to retrieval health and does not change
  `total_failure`, which continues to guard model availability independently (ADR-0009).
- If prompt caching ever returns — a provider with a lower floor, or a prefix that grows back —
  cache-ratio alerting must be reconsidered. The underlying data needs no new work:
  `ingest.run_llm_usage` already stores `cache_read_input_tokens` and
  `cache_creation_input_tokens` per `(run, stage)`.
