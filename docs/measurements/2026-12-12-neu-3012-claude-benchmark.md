# Link, cluster and summarize on Claude against DeepInfra — 2026-12-12

> NEU-3012, spec `docs/specs/NEU-3012-claude-benchmark-on-back-data.md`. Each stage was run three
> times on its production pair (DeepInfra) and on the Claude candidates, cheapest first, through
> the three validators' new `--provider`/`--model` arm and the NEU-2741 cluster replay.
>
> - **Date:** 2026-12-12, in the dev container, against the local copy of production. Its last
>   ingest run finished 2026-12-11 01:00 UTC. No `task db:refresh` between the first run and the
>   last.
> - **Effort:** unset on every Claude arm (each model's default). No `*_EFFORT` variable is set in
>   the container.
> - **Replay payloads:** Section E of `2026-12-03-neu-2741-queries.sql`, 118 lines, SHA-256
>   `8ff310275746083e631f226a11a06025e021839ca920c35182db100e8bc73c5b`. Not committed, as before.
>   `--labelled-only` drops the 23 decided after the NEU-2741 reading and keeps the 95.
> - **Payload check: passed.** The committed `2026-12-03-neu-2778-replies.jsonl.gz`, scored on
>   today's payloads (`--wording new --joining --stage … --labelled-only`), reads exactly as the
>   12-03 doc: later signings re-routed 31, 31, 32; continuation calls re-routed 2, 1, 1;
>   new-event attaches re-routed 19, 21, 23. By D-3012.6 those runs read 34, 32, 32 of 37 later
>   signings ending as a new casting event and 18, 19, 18 of 24 continuation calls ending
>   attached.
> - **Spend:** Anthropic $25.46, plus a stopped Haiku 5.5 link run whose cost was not recorded (at
>   most one run, $0.64). DeepInfra $1.83. Under the $60 cap.

## Outcome

| Stage | Production pair | Candidates run | Verdict by the pass rule | Choice |
|---|---|---|---|---|
| link | DeepSeek V4-Flash | Haiku 5.5, Sonnet 5.5 (one run) | **no candidate passed** (link F1) | stays on DeepInfra |
| cluster | DeepSeek V4-Pro | Sonnet 5.5, Opus 5.5 | Sonnet fails (replay `parse_ok`), **Opus passes** | **Opus 5.5** |
| summarize | DeepSeek V4-Flash | Haiku 5.5 | **Haiku passes** | **Haiku 5.5** |

**The link verdict is the pre-registered one, and it measures the wrong thing.** Link F1 treats
every story labelled `about` a film as one to link, including reactions, interviews and
roundups that the news-value axis says production should drop. Scored on what production
should publish (about the film *and* production news), both Claude models are more accurate
than the production model: should-publish F1 0.80 to 0.82 against 0.70 to 0.71, with precision
about 0.90 against 0.60. About 40% of what DeepSeek V4-Flash links is not production news. See
[Link, scored on what production publishes](#link-scored-on-what-production-publishes). The
rule was fixed before any run, so it stands as the verdict here. Routing is NEU-3013's to decide,
and it should not decide link on link F1.

The monthly projection of the chosen mix (cluster on Opus 5.5, summarize on Haiku 5.5) is
**$15.94 without caching** and $9.49 with it, against **$139** of headroom.

## What was run, and what was repeated

| Stage | Arm | Runs | Raw replies |
|---|---|---|---|
| link | DeepSeek V4-Flash | 3 | `…-link-deepseek-v4-flash.jsonl.gz` |
| link | Haiku 5.5 | 3 | `…-link-haiku-5-5.jsonl.gz` |
| link | Sonnet 5.5 | **1** | `…-link-sonnet-5-5.jsonl.gz` |
| cluster | DeepSeek V4-Pro, Sonnet 5.5, Opus 5.5 | 3 each | `…-cluster-<arm>.jsonl.gz` |
| cluster replay | DeepSeek V4-Pro, Sonnet 5.5, Opus 5.5 | 3 each | `…-replay-<arm>-replies.jsonl.gz`, scorer CSV `…-replay-<arm>.csv` |
| summarize | DeepSeek V4-Flash, Haiku 5.5 | 3 each | `…-summarize-<arm>.jsonl.gz` |

All paths are under `docs/measurements/` and start `2026-12-12-neu-3012-`.

- **Not run:** summarize on Sonnet 5.5, because Haiku 5.5 passed (D-3012.8). Link on Sonnet 5.5
  runs 2 and 3: run 1 scored link F1 0.640 against a bar of 0.812, and the verdict takes the
  worst of three runs, so no later run could change it. Tom chose to stop there and save about
  $23.
- **Repeated:** Opus 5.5 replay run 3. The Anthropic key in the dev `.env` belonged to an
  account whose credit ran out partway through it: 58 of 95 calls failed with "credit balance
  is too low". The key was replaced and the run sent again, once. The failed run's replies are
  kept as `…-replay-opus-5-5-run3-billing-failed-replies.jsonl.gz`. The Haiku 5.5 link arm was
  running at the same moment. It was stopped before it wrote anything and run again from the
  start.
- **Link runs with `--history`.** `validate_linking.py` as it stood aborted before any call:
  72 labelled films have been released since the fixture's 2026-08-08 pin, and the index read
  `as_of` drops them by their *current* status. `--history` (new, opt-in) reads each film's
  status and release date as they stood on the pin date. With it no labelled film is missing,
  and every link run, on every arm, offered the expected film for 523 of 538 `about` items, so
  the catalog did not move between arms. 11,629 of the catalog's 13,243 films entered it after
  the pin. Picks naming those read as "no link", as before. Absolute link
  numbers are therefore not comparable to the spec §5.11 history; the comparison between arms
  is.

## The pass rule (D-3012.7)

A candidate passes a stage when, on every judged number below, its lowest of three runs is no
lower than the production pair's lowest of three runs. Numbers are compared as the scripts
print them, and a tie passes.

| Stage | Script | Judged numbers |
|---|---|---|
| link | `validate_linking.py` | link F1, link precision, news-value precision, `parse_ok` rate |
| cluster | `validate_clustering.py` | purity, pairwise F1, `parse_ok` rate |
| cluster | the replay and its scorer | later signings ending as a new casting event, continuation calls ending attached, `parse_ok` rate |
| summarize | `validate_summaries.py` | cases passed of 4, `parse_ok` rate |

Cluster passes only when both scripts pass. The cheapest passing candidate is the stage's
choice.

## Link

`validate_linking.py --history --batch-size 10 --threshold 0.5 --limit 47 --floor 0.7
--repeats 3`, production's values (`docker-compose.prod.yml` fallbacks, and the code default
floor). Each run: 1,175 stories, 118 calls, mean 33.93 candidates, 439 stories at the 47 cap.
**Bold** marks the judged numbers.

| Arm | Run | **Link F1** | **Link P** | Link R | **News-value P** | News-value R | Leaks | **`parse_ok`** | Truncated | p50 / p95 ms | Tokens in / cache read / write / out (thinking) | Cost |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| DeepSeek V4-Flash | 1 | 0.813 | 0.950 | 0.710 | 0.640 | 0.866 | 138 | 0.992 | 0 | 2,670 / 3,117 | 3,699,511 / 157,696 / 0 / 70,660 | $0.3485 |
| | 2 | 0.820 | 0.951 | 0.721 | 0.629 | 0.862 | 144 | 1.000 | 0 | 2,667 / 3,106 | 3,631,833 / 225,280 / 0 / 69,359 | $0.3434 |
| | 3 | 0.812 | 0.962 | 0.703 | 0.621 | 0.834 | 144 | 1.000 | 0 | 2,655 / 2,959 | 3,627,832 / 229,376 / 0 / 70,451 | $0.3433 |
| Haiku 5.5 | 1 | 0.592 | 0.970 | 0.426 | 0.930 | 0.753 | 16 | 1.000 | 0 | 7,933 / 12,350 | 5,265,235 / 334,854 / 2,862 / 226,967 (153,431) | $0.6437 |
| | 2 | 0.579 | 0.969 | 0.413 | 0.923 | 0.724 | 17 | 0.992 | 0 | 7,980 / 12,028 | 5,265,455 / 337,716 / 0 / 227,022 (153,987) | $0.6434 |
| | 3 | 0.597 | 0.971 | 0.431 | 0.927 | 0.760 | 17 | 1.000 | 0 | 7,957 / 11,495 | 5,265,322 / 337,716 / 0 / 221,690 (148,165) | $0.6408 |
| Sonnet 5.5 | 1 | 0.640 | 0.977 | 0.476 | 0.855 | 0.774 | 37 | 0.975 | 0 | 5,013 / 11,040 | 5,265,338 / 334,854 / 2,862 / 80,593 (8,726) | $11.3772 |

Bar (production pair's lowest): link F1 0.812, link precision 0.950, news-value precision 0.621,
`parse_ok` 0.992.

- **Haiku 5.5 fails** on link F1 (0.579). It clears link precision (0.969), news-value precision
  (0.923) and `parse_ok` (0.992, a tie).
- **Sonnet 5.5 fails** on link F1 (0.640) and `parse_ok` (0.975), on its one run.

Failed calls: none on any arm. The `parse_ok` misses are replies that did not parse, and their
stories scored unlinked.

### Link, scored on what production publishes

Reported, not judged. Each stored reply was rescored with no model call against a target that
links a story only when it is `about` its film *and* production news. The rescore maps each
reply's decisions onto the batch by position; a few replies list them out of order, so it
reproduces the stored link F1 to within 0.013, not exactly. `validate_linking.py` now prints
this score itself (`SHOULD-PUBLISH`), so later runs need no rescore.

| Arm | Run | TP | FP | FN | Precision | Recall | **Should-publish F1** |
|---|---|---|---|---|---|---|---|
| DeepSeek V4-Flash | 1 | 244 | 158 | 39 | 0.607 | 0.862 | 0.712 |
| | 2 | 244 | 164 | 39 | 0.598 | 0.862 | 0.706 |
| | 3 | 235 | 158 | 48 | 0.598 | 0.830 | 0.695 |
| Haiku 5.5 | 1 | 206 | 23 | 77 | 0.900 | 0.728 | 0.805 |
| | 2 | 204 | 24 | 79 | 0.895 | 0.721 | 0.798 |
| | 3 | 211 | 24 | 72 | 0.898 | 0.746 | 0.815 |
| Sonnet 5.5 | 1 | 219 | 43 | 64 | 0.836 | 0.774 | 0.804 |

283 of the 1,175 stories are production news about a tracked film. DeepSeek V4-Flash finds
more of them (recall 0.83 to 0.86) and publishes 158 to 164 stories it should not. Haiku 5.5
finds fewer (0.72 to 0.75) and publishes 23 or 24 it should not.

**Confidence is not the explanation.** Haiku 5.5 rates its picks lower than DeepSeek does
(median pick confidence 0.60 against 0.95; 326 of its 597 picks fall under the 0.7 floor in run
1). Rescoring run 1 with the floor at 0 lifts its link F1 from 0.579 to 0.698 but leaves
should-publish F1 where it was (0.805 to 0.799). Sonnet 5.5 moves the same way (0.640 to 0.689;
0.804 to 0.806). What the floor drops are mostly stories that should not publish.

## Cluster

### `validate_clustering.py` (`--run-date 2026-12-12`)

20 films, 36 labelled stories, 33 gold pairs. **Bold** marks the judged numbers.

| Arm | Run | **Purity** | **Pairwise F1** | P / R | `event_type` agreement | **`parse_ok`** | p50 / p95 ms | Cost |
|---|---|---|---|---|---|---|---|---|
| DeepSeek V4-Pro | 1–3 | 1.000 | 1.000 | 1.000 / 1.000 | 0.864 | 1.000 | 2,296 / 6,081; 2,776 / 7,610; 2,702 / 5,824 | $0.0316, $0.0252, $0.0258 |
| Sonnet 5.5 | 1–3 | 1.000 | 1.000 | 1.000 / 1.000 | 0.818 | 1.000 | 1,447 / 3,562; 1,452 / 3,518; 1,604 / 3,762 | $0.0920, $0.0921, $0.0963 |
| Opus 5.5 | 1–3 | 1.000 | 1.000 | 1.000 / 1.000 | 0.818 | 1.000 | 1,886 / 6,606; 2,251 / 6,126; 2,049 / 6,357 | $0.2137, $0.2123, $0.2156 |

Every run of every arm scored the same; no call failed or was truncated. The fixture cannot
separate these models: 33 of its 35 within-film pairs are one event.

### The replay (`--wordings old --labelled-only`) and its scorer

The scorer ran as NEU-2778 ran it: `--wording old --joining --stage
2026-12-03-neu-2778-film-stage.jsonl --cast 2026-12-03-neu-2744-decision-cast.jsonl
--labelled-only`. 95 calls per run. **Bold** marks the judged numbers.

| Arm | Run | **Later signings → new casting (of 37)** | **Continuations attached (of 24)** | **`parse_ok`** | Re-routed: later / continuation / new-event | Grouping right: later / not-signing / new-event / continuation | Mention yield | p50 / p95 ms | Cost |
|---|---|---|---|---|---|---|---|---|---|
| DeepSeek V4-Pro | 1 | 34 | 18 | 1.000 | 31 / 1 / 20 | 2 / 1 / 7 / 19 | 34 of 34 | 6,492 / 13,398 | $0.2647 |
| | 2 | 31 | 16 | 0.989 | 30 / 2 / 17 | 1 / 1 / 14 / 18 | 34 of 34 | 6,078 / 12,879 | $0.2283 |
| | 3 | 33 | 19 | 1.000 | 32 / 1 / 18 | 1 / 1 / 12 / 20 | 34 of 35 | 5,423 / 14,766 | $0.2183 |
| Sonnet 5.5 | 1 | 37 | 17 | 0.989 | 1 / 2 / 0 | 36 / 1 / 32 / 18 | 2 of 2 | 4,599 / 10,284 | $1.0803 |
| | 2 | 35 | 17 | 0.989 | 1 / 1 / 0 | 34 / 0 / 32 / 17 | 2 of 2 | 4,608 / 10,324 | $1.0143 |
| | 3 | 36 | 17 | 0.979 | 1 / 1 / 0 | 35 / 1 / 32 / 17 | 2 of 2 | 4,647 / 10,333 | $1.0485 |
| Opus 5.5 | 1 | 36 | 19 | 1.000 | 1 / 0 / 0 | 35 / 0 / 32 / 19 | 2 of 2 | 7,118 / 15,210 | $2.4925 |
| | 2 | 36 | 19 | 1.000 | 1 / 0 / 1 | 35 / 0 / 31 / 19 | 2 of 2 | 6,906 / 15,245 | $2.3410 |
| | 3 (re-run) | 36 | 20 | 1.000 | 0 / 0 / 0 | 36 / 1 / 32 / 20 | 2 of 2 | 7,472 / 15,350 | $2.4659 |

Bar (production pair's lowest): 31 of 37, 16 of 24, `parse_ok` 0.989. No call failed or was
truncated (the billing-failed Opus run aside).

- **Sonnet 5.5 fails** on `parse_ok`: 0.979 in run 3, one more unparsed reply than the bar.
  It clears both end outcomes.
- **Opus 5.5 passes** every judged number on both scripts. **Cluster's choice is Opus 5.5.**

The Claude models form a later signing's new casting event themselves (`model-new-casting`)
rather than attaching it and leaving the re-route check to catch it. So the re-routed counts
fall to 0 or 1 and the mention yield to 2 attaches, which is why D-3012.6 judges where each
decision ends instead. Four of the later signings are on films whose casting beats were stale
on the day; a `model-new-casting` there would be dropped by the create branch, the same four
decisions for every arm.

Tokens per run, input / cache read / cache write / output (thinking): DeepSeek V4-Pro 52,018 /
242,176 / 0 / 66,476 (0), then 24,114 / 270,080 and 16,434 / 277,760 on the warm runs; Sonnet
5.5 62,955 / 323,604 / 21,816 / 86,753 (7,187), then 62,955 / 345,420 / 0 / 85,382 (7,378) and
88,803 (8,785); Opus 5.5 62,955 / 323,604 / 21,816 / 103,342 (26,587), 62,955 / 345,420 / 0 /
101,005 (24,473), and on the re-run 62,955 / 323,604 / 21,816 / 102,013 (25,951).

## Summarize

`validate_summaries.py --judge-provider anthropic --judge-model claude-opus-5-5`.

| Arm | Run | **Cases passed (of 4)** | **`parse_ok`** | p50 / p95 ms | Tokens in / cache read / write / out (thinking) | Cost | Judge cost |
|---|---|---|---|---|---|---|---|
| DeepSeek V4-Flash | 1 | 4 | 1.000 | 362 / 537 | 4,255 / 0 / 0 / 78 | $0.0004 | $0.0106 |
| | 2 | 4 | 1.000 | 340 / 604 | 159 / 4,096 / 0 / 73 | $0.0001 | $0.0134 |
| | 3 | 4 | 1.000 | 295 / 524 | 159 / 4,096 / 0 / 69 | $0.0001 | $0.0112 |
| Haiku 5.5 | 1 | 4 | 1.000 | 1,598 / 3,165 | 472 / 4,236 / 1,412 / 1,117 (987) | $0.0008 | $0.0106 |
| | 2 | 4 | 1.000 | 1,535 / 3,659 | 472 / 5,648 / 0 / 1,480 (1,340) | $0.0008 | $0.0111 |
| | 3 | 4 | 1.000 | 1,534 / 2,744 | 472 / 5,648 / 0 / 1,265 (1,155) | $0.0007 | $0.0104 |

**Haiku 5.5 passes; summarize's choice is Haiku 5.5.** No judge reply had to be asked again.

## Projection (D-3012.9)

Production's own tokens over the 30 days to the local copy's last ingest run (2026-11-11 01:00
to 2026-12-11 01:00 UTC), from `2026-12-12-neu-3012-queries.sql`:

| Stage | Pair | Calls | Warm (≤ 5 min after the last) | Input, all | Output | Cost |
|---|---|---|---|---|---|---|
| link | DeepInfra DeepSeek V4-Flash | 776 | 745 | 26,573,815 | 446,834 | $2.43 |
| cluster | DeepInfra DeepSeek V4-Pro | 504 | 473 | 1,574,481 | 228,915 | $1.38 |
| summarize | DeepInfra DeepSeek V4-Flash | 174 | 146 | 210,006 | 4,504 | $0.02 |
| resolve | DeepInfra DeepSeek V4-Pro | 76 | 52 | 80,348 | 2,749 | $0.10 |

Ratios, candidate over production arm, on the same benchmark prompts, all runs summed:

| Stage → model | Input ratio | Output ratio (thinking in) | From | Prefix (Claude tokens) |
|---|---|---|---|---|
| cluster → Opus 5.5 | 1.3881 | 1.5559 | the replay, runs 1, 2 and the re-run | 3,636 |
| summarize → Haiku 5.5 | 1.4383 | 17.5545 | `validate_summaries.py` | 1,412 |

`T` and `O` are production's input and output times the ratios. `C` is the warm calls times the
prefix, and `W` the other calls times the prefix.

| Stage → model | T | O | C | W | Measured | No caching |
|---|---|---|---|---|---|---|
| cluster → Opus 5.5 | 2,185,560 | 356,160 | 1,719,828 | 112,716 | $9.44 | $15.87 |
| summarize → Haiku 5.5 | 302,053 | 79,066 | 206,152 | 39,536 | $0.05 | $0.07 |
| **Chosen mix** | | | | | **$9.49** | **$15.94** |

**$15.94 a month without caching, against $139.** The $139 is the $175 left of the $200
Anthropic allowance after sundayspin.fm over the 30 days to 2026-12-12 (read from the Console
that day and recorded in tvbf's NEU-3016 paragraph), less $36 held as headroom for 100 tvbf
users on Opus 5.5 at $0.36 each. tvbf has not switched; the $36 is a planning figure. Link
($2.43 over the 30 days) and resolve ($0.10) stay on DeepInfra and are not in the Anthropic
figure.

What-if, for NEU-3013: **link on Haiku 5.5** would add $4.39 measured, $4.58 without caching
(input ratio 1.4526, output ratio 3.2103, prefix 2,862). Its largest production link prompt,
40,919 tokens times the input ratio, is 59,439: under the 100,000-token threshold, so no call
would take the long-prompt card.

## What this does not cover

- **Resolve.** It has no labelled set and its payloads are not stored.
- **Over-merging beyond the 95 replayed decisions.** `validate_clustering.py` sends no existing
  events and cannot see an over-merge; every arm scored 1.000 on it.
- **Summarize beyond four cases.**
- **Any effort but the default.** Whether `low` would pass is unmeasured.
- **Production's rule rejections.** In production they keep some stories from the model; the
  fixture sends every story with a candidate.
- **Should-publish F1 as a verdict.** It is reported here, rescored approximately, and was not
  part of the pre-registered rule.
- **Link on Opus 5.5.** It was not a link candidate (D-3012.8).
