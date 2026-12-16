# Linking and clustering hourly instead of once a day — 2026-12-15

> NEU-3040, spec `docs/specs/NEU-3040-hourly-link-cadence.md`, which was committed before any
> run and governs this doc. It builds on `docs/specs/NEU-3031-end-to-end-split-spike.md` (the
> harness and the event score) and on `2026-12-14-neu-3038-end-to-end.md`, which adopted
> `identity>cluster-news`, the arrangement replayed here.
>
> - **Date:** 2026-12-15 and 16 (UTC), in the dev containers, against the local copy of
>   production as of `task db:refresh` on 2026-12-14. The last story was fetched at
>   2026-12-14 18:00 UTC. The source database's row counts were the same before and after
>   every run.
> - **Effort:** unset on every Claude call, as in NEU-3037 to NEU-3039.
> - **Labels:** Sonnet 5.5's, revised by NEU-3039 (`training.labels.3039.jsonl`,
>   `training.events.3039.jsonl`). A score compares cadences. It is not an accuracy claim.
> - **Data:** each run's `summary.json`, `films_added.json`, and gzipped `events.jsonl` and
>   `stories.jsonl` are committed under `2026-12-15-neu-3040-runs/<window>-<cadence>/`, with
>   each `cadence` report beside them and the rule's verdict in `rule.json`. Replies and logs
>   stay under the gitignored `replays/3040/`.

## Outcome

- **Switch to `hourly-recheck`.** It is the only cadence that qualifies under D-3040.3. Over
  the four training weeks it scores event F1 0.722 against `daily`'s 0.731 (0.009 below) and
  recall 0.684 against 0.680 (0.004 above). It projects at $18.40 a month, and its median
  fetch-to-publish latency is 6 minutes against 14.1 hours. The follow-up to ship it is
  **NEU-3057**, blocked by NEU-3048.
- **Without the recheck, hourly loses a tenth of recall.** Over the last week, plain `hourly`
  finds 35 true events where `daily` finds 42: F1 0.095 and recall 0.101 below `daily`. Most
  of the loss is late films. All 15 of the week's should-publish stories judged before their
  film entered the catalog were rejected, and a link rejection is final.
- **The recheck recovers the late films.** Over four weeks, all 96 should-publish stories
  whose film entered the catalog after their fetch were judged before it under
  `hourly-recheck`. The recheck recovered 79 of them. `daily` judged none of the 96 before
  its film entered the catalog: production's daily run always came after the film.
- **Linking hourly while clustering daily gains nothing.** `link-hourly` loses the same
  recall as `hourly` and still publishes at the daily step (median 12.6 hours).
- **Cluster calls rise by 45%, not a third.** `hourly-recheck` made 602 cluster calls to
  `daily`'s 416 (the spec estimated 1.35×), which is $2.97 a month more.
- **Summaries miss more stories.** 12.7% of the events `hourly-recheck` creates gain a story
  at a later step, against 5.4% under `daily`. A summary is written once, so the shipping
  ticket must decide whether to refresh it.
- **Spend: $21.66 of $35** (§ *Spend*).

## The rule (D-3040.3)

Each cadence is compared with `daily` over the same window, on unrounded pooled scores. A
cadence qualifies when its event F1 and recall are each no more than 0.03 below `daily`'s,
its projected cost is at most $30 a month, and its median latency is at most 2 hours.

| Cadence | Window | F1 below `daily` | Recall below `daily` | $/month | Median latency | Qualifies |
|---|---|---|---|---|---|---|
| `hourly` | last week | 0.095 ✗ | 0.101 ✗ | $20.25 ✓ | 0.09 h ✓ | no |
| `link-hourly` | last week | 0.107 ✗ | 0.116 ✗ | $15.30 ✓ | 12.61 h ✗ | no |
| `hourly-recheck` | four weeks | 0.009 ✓ | −0.004 ✓ | $18.40 ✓ | 0.09 h ✓ | **yes** |

Only `hourly-recheck` qualifies, so the tie-break never applies. Its last-week recall, read
out of its four-week run, is 0.652 against `hourly`'s 0.507. `spike_score.py cadence-rule`
gives the same verdict (`rule.json`): **switch to `hourly-recheck`**.

## Event scores

`compute_event_metrics` against the labelled true events in each window. *Right* is
published events matched to a true event.

| Window | Cadence | Published | Right | True | Precision | Recall | F1 |
|---|---|---|---|---|---|---|---|
| last week | `daily` | 54 | 42 | 69 | 0.778 | 0.609 | 0.683 |
| last week | `hourly` | 50 | 35 | 69 | 0.700 | 0.507 | 0.588 |
| last week | `link-hourly` | 49 | 34 | 69 | 0.694 | 0.493 | 0.576 |
| four weeks | `daily` | 232 | 183 | 269 | 0.789 | 0.680 | 0.731 |
| four weeks | `hourly-recheck` | 241 | 184 | 269 | 0.764 | 0.684 | 0.722 |

Week by week, out of the four-week runs. A week's score cuts both true and published events
to that week's stories.

| Week of | `daily` P / R / F1 | `hourly-recheck` P / R / F1 |
|---|---|---|
| 2026-11-09 | 0.817 / 0.705 / 0.757 | 0.786 / 0.695 / 0.737 |
| 2026-11-16 | 0.782 / 0.717 / 0.748 | 0.774 / 0.683 / 0.726 |
| 2026-11-23 | 0.805 / 0.688 / 0.742 | 0.773 / 0.708 / 0.739 |
| 2026-11-30 | 0.724 / 0.609 / 0.661 | 0.714 / 0.652 / 0.682 |

`hourly-recheck` is within 0.03 of `daily`'s F1 in every week. It trades a little precision
for recall: it publishes 9 more events, one of them right. The one-week `daily` run scores
F1 0.683, close to NEU-3039's 0.694 for the same arrangement and week. Run noise is about
0.03.

## Cost and cluster calls

Each stage's figure from NEU-3038's $15.43 projection (link $0.11, cluster $15.25,
summarize $0.07), times the cadence's uncached cost for that stage over `daily`'s on the same
window. Summarize scales with the events created, one summary each.

| Window | Cadence | Link | Cluster | Summarize | Total/month | Cluster calls |
|---|---|---|---|---|---|---|
| last week | `daily` | $0.11 | $15.25 | $0.07 | $15.43 | 91 |
| last week | `hourly` | $0.11 | $20.08 | $0.06 | $20.25 | 155 |
| last week | `link-hourly` | $0.11 | $15.13 | $0.06 | $15.30 | 96 |
| four weeks | `daily` | $0.11 | $15.25 | $0.07 | $15.43 | 416 |
| four weeks | `hourly-recheck` | $0.12 | $18.21 | $0.07 | $18.40 | 602 |

Cluster calls count every call asked, cached or not. Link cost hardly moves: an hourly step
asks the same per-story questions, with fewer stories each.

## Latency

Per event the replay created in the window, this is the time from the earliest fetch among
the stories the event was created with to the step that created it, plus 5.5 minutes
(production's mean link and synthesize run time). Two choices go beyond the spec's wording,
and both are deliberate:

- **Founding stories only.** A story that joined the event later says nothing about when it
  was first published, so its fetch is not read.
- **Events founded on the window's last day are left out.** `daily` places a story fetched
  after that day's 09:00 run on that run, before its own fetch, because the replay's window
  ends there. This would make its latency negative. The hourly cadences have no such clamp.

| Window | Cadence | Events | Median | 90th percentile | Over 2 hours |
|---|---|---|---|---|---|
| last week | `daily` | 47 | 13.1 h | 18.1 h | — |
| last week | `hourly` | 42 | 0.09 h | 0.09 h | 0% |
| last week | `link-hourly` | 40 | 12.6 h | 18.1 h | — |
| four weeks | `daily` | 221 | 14.1 h | 19.1 h | 99.5% |
| four weeks | `hourly-recheck` | 228 | 0.09 h | 16.1 h | 22.8% |

`hourly-recheck`'s tail is the events the daily step creates: recovered late films, and
stories whose first verdict came at the daily step. An hour's run holds fewer stories than
the daily one, so if anything the 5.5 minutes overstates the hourly cadences' latency.

## Late films

Should-publish stories whose labelled film entered the catalog after the story was fetched.
*Judged before its film* means the first link verdict came at a step whose catalog did not
hold the film. It was created at or after that step's instant, so `without_films_ingested_after`
dropped it.

| Window | Cadence | Fetched before film | Judged before film | First verdict | Recovered by recheck | Lost | Linked elsewhere |
|---|---|---|---|---|---|---|---|
| last week | `daily` | 15 | 0 | — | — | — | — |
| last week | `hourly` | 15 | 15 | 15 rejected by the link call | — | 15 | 0 |
| last week | `link-hourly` | 15 | 15 | 15 rejected by the link call | — | 15 | 0 |
| four weeks | `daily` | 96 | 0 | — | — | — | — |
| four weeks | `hourly-recheck` | 96 | 96 | 94 rejected by the link call, 2 linked to another film | 79 | 16 | 1 |

The four-week `daily` row matches the spec's 96 and confirms its finding: production's daily
run always came after the film. Under `hourly-recheck`, 93 of the 96 were rechecked. Of the
16 lost:

- **11 were recovered, then rejected by the cluster stage** as `stale-stage` (5 casting,
  4 production wrap, 2 announced). `daily` rejects the same 11 stories the same way, so this
  is not a cadence effect.
- **3 were rechecked and rejected again** by the link call (`mention`, `no-match`,
  `off-topic`).
- **2 were never rechecked.** Their offered top 2 at the daily step held no film that was new
  since their verdict.

The one story linked to another film at its first verdict stayed linked to it. The recheck
cannot reopen a link (D-3040.2). In all, the recheck reopened 97 stories, should-publish or
not, and the link call linked 92 of them.

## Summaries (D-3040.6)

Of the events a replay created, how many gained a story at a later step than the one that
created them. A summary is written once from the stories the event holds then, so these
are the summaries that miss a story.

| Window | Cadence | Events created | Gain a story later | Share |
|---|---|---|---|---|
| last week | `daily` | 47 | 1 | 2.1% |
| last week | `hourly` | 42 | 5 | 11.9% |
| last week | `link-hourly` | 42 | 1 | 2.4% |
| four weeks | `daily` | 223 | 12 | 5.4% |
| four weeks | `hourly-recheck` | 229 | 29 | 12.7% |

## The harness

`scripts/replay_arrangement.py --cadence`, at the commit that adds this doc:

- **Steps.** An hourly cadence takes a step per UTC hour, at the instant production's
  `feeds` run for that hour finished (all 672 hours had one). The 09:00 hour's step is the
  daily step, at production's link start that day. A closing step at the window's end links
  and clusters what is left, as `daily` judges its last day's stories at that day's run.
  `daily` is unchanged: one step a day, the same instants, and the same cache keys (pinned in
  `test_link_cadence.py`).
- **The catalog at a step** leaves out films created after its instant, with credits rewound
  to it, and with status history read at it.
- **The ranking is cut to the offered films before the top 2 are taken** (D-3040.5), in
  every cadence. This changes `daily` only where a ranked top-2 film is not among a story's
  candidates: 16 story-steps over four weeks and 7 over the last week (`ranking_gaps`,
  `ranked-not-offered`). Under the hourly cadences there were 124 and 24, the late films. No
  story lacked a ranking.
- **The recheck** (D-3040.2) runs at `hourly-recheck`'s daily step, before the step's new
  stories. It reopens a story the link call rejected, or rejected for having no candidates,
  that is still inside the recency window and whose offered top 2 includes a film created at
  or after its last verdict. Reopened stories are linked first.
- **Sanity check:** the replay's link verdicts match production's on 96.4% (`daily`, last
  week), 95.1% (`hourly`, `link-hourly`), 96.5% (`daily`, four weeks) and 96.3%
  (`hourly-recheck`) of the stories production's model decided.

## Spend

| Run | Spent | Uncached |
|---|---|---|
| Smoke test, four cadences, 2026-11-30 | $0.76 | $1.73 |
| `daily`, last week | $0.90 | $2.23 |
| `hourly`, last week | $2.25 | $2.91 |
| `link-hourly`, last week | $1.03 | $2.21 |
| `daily`, four weeks | $8.34 | $9.04 |
| `hourly-recheck`, four weeks | $8.39 | $10.76 |
| **Total** | **$21.66** | |

Before the last run its cost was projected from the others: $0.20 for link plus $8.84 for
cluster times 1.32 (`hourly`'s cluster cost over `daily`'s on the last week) is about
$11.80, for a total near $25. The reply cache was on throughout. No run failed or was
repeated: no link batch or cluster call failed in any of them.

## Commands

From the worktree root, with `spike-data/` and `replays/cache/` copied in from the main
checkout. The replays ran one at a time, because each copies the database as a template.

```sh
# A replay (replays/3040/run.sh): <window> is 2026-11-30 → 2026-12-07 or 2026-11-09 → 2026-12-07
docker compose exec -T upmovies-backend python scripts/replay_arrangement.py \
  --arrangement 'identity>cluster-news' --cadence <cadence> --from <from> --to <to> \
  --out replays/3040/<window>/<cadence> \
  --news-scores spike-data/ml/news.scores.jsonl --ranks spike-data/rank/people.ranks.jsonl

# A row of this doc, from the committed copies
D=docs/measurements/2026-12-15-neu-3040-runs
docker compose exec -T upmovies-backend python scripts/spike_score.py cadence \
  --run $D/four-hourly-recheck --daily $D/four-daily \
  --rows spike-data/training.jsonl --labels spike-data/training.labels.3039.jsonl \
  --events spike-data/training.events.3039.jsonl --out $D/four-hourly-recheck.cadence.json

# The rule
docker compose exec -T upmovies-backend python scripts/spike_score.py cadence-rule \
  --reports $D/week-hourly.cadence.json $D/week-link-hourly.cadence.json \
  $D/four-hourly-recheck.cadence.json
```

Each last-week cadence is scored with `--daily $D/week-daily`, and each four-week one with
`--daily $D/four-daily`.

## Approximations

NEU-3031's replay approximations apply to every cadence. These are added:

- **`hourly` is compared with `hourly-recheck` on the last week only, and loosely.**
  `hourly-recheck`'s last week is read out of its four-week run, which starts that week with
  three weeks of replayed events behind it. `hourly` starts it from production's. The rule
  compares each with `daily` over its own window, so the decision does not rest on this.
- **Rankings were computed on the daily candidates.** An hourly step drops the films not yet
  in the catalog and keeps the order. A ranker run at that step could order the rest
  differently.
- **The catalog the cluster stage reads is today's,** as in every replay. That is where the
  11 `stale-stage` rejections above come from in both cadences.
- **One run each.** Run noise is about 0.03, the size of the rule's tolerance. The
  week-by-week scores show `hourly-recheck` within 0.03 of `daily` in every week, and
  `hourly` misses by more than three times the tolerance.
- **The labels are a model's,** made from candidates read at the daily step.
- **Latency is modelled,** not measured: a step's instant plus a fixed run time.

## Out of scope

- Shipping the change. That is NEU-3057, which carries the spec's list of what this spike
  does not settle: reopening a rejected story, health checks over small runs, summary
  refreshes, deploys while runs are live, and NEU-3045's batch-only grouping.
- Any other interval, such as every four hours. `hourly-recheck` passes, so none is
  suggested.
- The training-week labels only were read. No hold-out story was read.
