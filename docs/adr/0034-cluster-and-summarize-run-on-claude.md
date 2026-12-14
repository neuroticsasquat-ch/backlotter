# ADR-0034 — Cluster and summarize run on Claude; link and resolve stay on DeepInfra

**Status:** Accepted 2026-12-13 (NEU-3013, spec
`../specs/NEU-3013-route-cluster-and-summarize-to-claude.md`). Supersedes
[ADR-0012](0012-production-runs-on-deepinfra.md) for the `cluster` and `summarize` stages. The
numbers are in
[`2026-12-12-neu-3012-claude-benchmark.md`](../measurements/2026-12-12-neu-3012-claude-benchmark.md).

**Note, 2026-12-14 (NEU-3047):** with `LINK_ARRANGEMENT=identity>cluster-news`
([ADR-0035](0035-a-classifier-rejects-the-model-judges-identity-the-cluster-call-judges-news.md))
the routing here is unchanged, but the prompts are not: the `link` call on DeepInfra asks about
identity alone, and the `cluster` call on Claude judges news value with the cluster-news prompt.

## Context

ADR-0012 moved all four model stages to DeepInfra: there were no users, DeepInfra was cheaper,
and one provider meant one credential and one balance to watch. Since then the current Claude
models have shipped, and an Anthropic allowance is already paid for. NEU-3012 measured them
against the DeepInfra pairs on the labelled back data, three runs per arm (one for Sonnet
5.5 on link, whose first run already settled its verdict), under a pass rule
fixed before any run (D-3012.7): a candidate passes a stage when, on every judged number, its
lowest of three runs is no lower than the production pair's lowest. The cheapest passing
candidate is the stage's choice.

## Decision

| Stage | Provider | Model | Effort |
|---|---|---|---|
| link | `deepinfra` | `deepseek-ai/DeepSeek-V4-Flash` | — (unchanged) |
| cluster | `anthropic` | `claude-opus-5-5` | unset |
| summarize | `anthropic` | `claude-haiku-5-5` | unset |
| resolve | `deepinfra` | `deepseek-ai/DeepSeek-V4-Pro` | — (unchanged) |

- **Cluster → Opus 5.5.** It passes every judged number on both scripts. On
  `validate_clustering.py` every arm scored purity and pairwise F1 1.000 with `parse_ok` 1.000.
  On the replay its lowest run had 36 of 37 later signings ending as a new casting event and 19
  of 24 continuations attached, with `parse_ok` 1.000, against the production pair's 31, 16 and
  0.989. Sonnet 5.5, the cheaper candidate, failed `parse_ok` by one reply (0.979).
- **Summarize → Haiku 5.5.** 4 of 4 cases on every run, `parse_ok` 1.000, the same as the
  production pair.
- **Effort stays unset** on every stage. That is what the benchmark ran (D-3012.8) and what the
  thinking headroom was measured at (D-3011.5).

The values live in each production resource's Coolify UI (the API and the worker); the compose
fallbacks are seeds for a fresh environment. `python scripts/check_stage_routing.py` makes one
real call per stage in a container and is the proof after any routing change.

## Link and resolve stay

**Link is not switched, pending NEU-3031.** No candidate passed: Haiku 5.5's lowest link F1
was 0.579 and Sonnet 5.5's 0.640, against a bar of 0.812. The measurement doc argues link F1
measures the wrong thing: on what production should publish (about the film *and* production
news), Haiku 5.5 scored should-publish F1 0.80 to 0.82 against 0.70 to 0.71, trading recall
(0.72–0.75 against 0.83–0.86) for precision (about 0.90 against 0.60). That score was computed
after the run, approximately, and trades recall on the stage ADR-0009 calls the lossy one.
NEU-3031 tests that trade against the end result. So link is recorded as *not switched*, not as
a stage Claude lost.

**Resolve was not benchmarked.** It has no labelled set and its payloads are not stored. It
stays on DeepInfra.

## Two providers again

ADR-0012 chose one provider for one credential and one balance to watch. This reverses that for
two stages. It is acceptable because each failure is loud:

- A stage whose provider has no credential fails the container at boot
  (`validate_stage_configuration`).
- A failed call fails its stage, the daily job fails, and its push deadman fires.
- Production's Anthropic key is from a workspace only backlotter uses, with a **$40 monthly
  spend limit**, about 2.5 times the projection. Past it the cluster call fails, which is the
  deadman again: a wrong projection shows itself without a watch.

## Consequences

- **Cost.** The chosen mix projects to **$15.94 a month without caching** ($9.49 with), against
  $139 of headroom in the allowance. Link ($2.43 a month) and resolve ($0.10) stay on DeepInfra.
- **Latency.** Summarize's p50 moves from about 0.3 s to about 1.5 s, and cluster's replay p95
  reached 15.4 s, inside the 60 s call timeout. Neither matters on a nightly job.
- **Caching.** Anthropic's explicit caching now engages on both stages' stable prefixes (3,636
  tokens for cluster, 1,412 for summarize).
- **Rollback is env-only.** Set `CLUSTER_PROVIDER`, `CLUSTER_MODEL`, `SUMMARY_PROVIDER` and
  `SUMMARY_MODEL` back to the DeepInfra pairs in both Coolify UIs and redeploy both.
  `DEEPINFRA_API_KEY` stays set. `scripts/check_stage_routing.py` proves it.

## What the benchmark does not cover

- Over-merging beyond the 95 replayed decisions. `validate_clustering.py` sends no existing
  events and cannot see an over-merge.
- Summarize beyond four cases.
- Any effort but the default.

## Considered alternatives

- **Link on Haiku 5.5 now**, on should-publish F1. Rejected: it overrides a pre-registered rule
  with a number chosen after seeing the result.
- **Holding cluster and summarize until NEU-3031 reports.** Rejected: their verdicts do not
  depend on it.
- **An env-only flip that leaves the compose fallbacks on DeepInfra.** Rejected: the fallbacks
  are documented as production's values, so a rebuilt resource would route a stage back to
  DeepInfra with nothing saying so.
- **Cluster on Sonnet 5.5**, the cheaper candidate. It failed the replay's `parse_ok` by one
  reply, so by the rule fixed beforehand it did not pass.
