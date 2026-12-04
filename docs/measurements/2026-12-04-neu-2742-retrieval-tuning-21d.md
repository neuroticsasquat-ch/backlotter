# Retrieval tuning — 2026-12-04 (21-day windows)

> NEU-2742, **the decision grid**: the constants in `link/retrieval/select.py` and
> `link/retrieval/health.py` are set from this note. The 45-day confirmation grid is
> `2026-12-04-neu-2742-retrieval-tuning-45d.md`.
> Design of record: `specs/backlotter-undated-film-discovery-project-spec.md` §7.2, the
> candidate-retrieval design spec §5.15, ADR-0010.
> Taken against a local copy of prod refreshed 2026-12-04 02:30 UTC: 13,107 films, of which
> **9,765** are active and indexed (3.6x NEU-1135's 2,695), 36,955 stories. The cast tranche
> opened 2026-08-14. K in force was 47 and T 0.5 (confirmed below).

## Outcome

| Constant | Was | Now | Basis |
|---|---|---|---|
| `LINK_RETRIEVAL_THRESHOLD` (T) | 0.5 | **0.5** (held) | T=0.6 loses every pick that scores the floor, which is the undated population; see *Threshold* |
| `LINK_RETRIEVAL_MAX_CANDIDATES` (K) | 47 | **119** | Deepest roster-era pick, rank 115 (both windows), plus the named margin of 4 |
| `LINK_RETRIEVAL_SATURATION_WARN_RATE` | 0.05 | **0.18** | Floor at K=119 is 6.7% on current traffic; 0.18 restores the ~2.7x margin the tier was designed with |
| `LINK_RETRIEVAL_MAX_ZERO_CANDIDATE_RATE` | 0.10 | **0.10** (held, and no longer able to catch a mis-set T) | See *The hard ceiling has gone slack* |

**Deploy:** these land only when both resources' Coolify UIs (API and `backlotter-worker`) carry
`LINK_RETRIEVAL_MAX_CANDIDATES=119` and `LINK_RETRIEVAL_SATURATION_WARN_RATE=0.18`, confirmed with
`printenv`. Coolify's entries shadow the code defaults and the compose seeds.

**Was saturation at K = 47 losing correct links? Yes, rarely, and always the same kind of
link:** against today's catalog K=47 drops 1 of 116 roster-era picks in this window (the deepest,
at rank 115), and 5 of the 410 links production made in the last 21 days now rank past 47,
every one of them a story linked to *Untitled James Bond Film*.

Saturation itself overstates the loss by a wide margin. 60% of stories saturate at K=47, and
about 1% of picks sit past the cap. Most of what the cap discards is floor-score collision noise.

## Two corpora, because the old one ran out

NEU-1135 measured recall over **roster-era picks**: links made before the 2026-08-08 20:30
retrieval cutover, which retrieval did not author. Every link in a window ending today was
made by retrieval, and the script excludes those as circular (§3.4), so the method as written
would report recall over zero picks. This pass therefore reads two corpora against the same
index, today's:

- **Roster-era** (`--until 2026-08-08T20:30`): 4,684 stories, 116 picks still in the active
  catalog. Independent ground truth, and the only corpus that decides K. Its stories are older
  than the cast tranche, but retrieval ranks a headline against film titles, and the titles are
  today's.
- **Current traffic** (window ending 2026-12-04 02:51): 5,135 stories, 410 picks, run with
  `--picks-linked-before none`. This is the corpus saturation, set size and the zero-candidate
  rate are read from, because its story mix is the one production sees. Its picks are circular,
  since each was offered at rank 47 or better when it was linked, so they serve only as a
  **truncation check**: any that now rank past 47 have been pushed out by catalog growth since,
  and give a lower bound on what K=47 loses today.

The script gained `--until` and a pick-rank section for this (NEU-2742).

## K and T in force

Production's env cannot be read from here, so the values were confirmed against what production
recorded. Replaying current traffic at K=47 gives **60.2% saturated, 40.92 mean offered**, and
`ingest.run_retrieval_health` recorded 59.5–60.4% and 40.7–41.1 for the weeks of 2026-11-16 to
2026-11-30. K=45 replays to 62.9% / 39.67 and K=50 to 55.8% / 42.68, so neither fits. The
recorded zero-candidate rate is 0.00%, which T=0.5 reproduces and T=0.6 (2.3%) does not.
**Production runs the code defaults: K=47, T=0.5.**

This is one comparison doing one job: it identifies K. That the grid lands this close to
production says it tracks the live rate as well as NEU-1135 found (1.11x), but it is not a
second, independent check. The replay also scores against today's index, a little larger than
the one those November runs saw, which, if anything, biases the replay high. Read the K=119
figures below as estimates of the live rate, to be confirmed by the post-deploy week.

## Roster-era corpus — decides K

### Threshold (uncapped)

| T | recall | picks | lost to T | zero-candidate | median | p90 | p99 | max | mean |
|---|---|---|---|---|---|---|---|---|---|
| 0.25 | **0.991** | 116 | 1 | 0 (0.0%) | 205 | 394 | 575 | 889 | 225.15 |
| 0.34 | **0.991** | 116 | 1 | 0 (0.0%) | 59 | 115 | 185 | 353 | 65.62 |
| 0.4 | **0.991** | 116 | 1 | 0 (0.0%) | 59 | 114 | 185 | 352 | 65.58 |
| 0.5 | **0.991** | 116 | 1 | 0 (0.0%) | 57 | 111 | 177 | 269 | 63.29 |
| 0.6 | **0.974** | 116 | 3 | 119 (2.5%) | 6 | 13 | 24 | 63 | 6.60 |
| 0.67 | **0.966** | 116 | 4 | 211 (4.5%) | 4 | 8 | 14 | 25 | 4.44 |
| 0.75 | **0.966** | 116 | 4 | 211 (4.5%) | 4 | 8 | 14 | 25 | 4.44 |
| 1.0 | **0.931** | 116 | 8 | 216 (4.6%) | 4 | 8 | 13 | 24 | 4.32 |

### Cap (T=0.5)

Deepest pick that cleared T=0.5: **rank 115**.

| K | recall | lost to cap | saturated | mean offered |
|---|---|---|---|---|
| 10 | 0.974 | 2 | 4636 (99.0%) | 9.98 |
| 20 | 0.983 | 1 | 4394 (93.8%) | 19.67 |
| 30 | 0.983 | 1 | 3911 (83.5%) | 28.60 |
| 40 | 0.983 | 1 | 3334 (71.2%) | 36.41 |
| **47** | **0.983** | **1** | **2914 (62.2%)** | **41.13** |
| 50 | 0.983 | 1 | 2740 (58.5%) | 42.96 |
| 60 | 0.983 | 1 | 2124 (45.3%) | 48.22 |
| 75 | 0.983 | 1 | 1422 (30.4%) | 53.89 |
| 100 | 0.983 | 1 | 643 (13.7%) | 59.27 |
| 112 | 0.983 | 1 | 434 (9.3%) | 60.66 |
| **115** | **0.991** | **0** | 387 (8.3%) | 60.93 |
| **119** | **0.991** | **0** | **338 (7.2%)** | **61.24** |
| 125 | 0.991 | 0 | 267 (5.7%) | 61.64 |
| 150 | 0.991 | 0 | 112 (2.4%) | 62.59 |
| 200 | 0.991 | 0 | 23 (0.5%) | 63.18 |
| 300 | 0.991 | 0 | 0 (0.0%) | 63.29 |

### Pick ranks

    n=115  median=3  p90=7  p95=8  p99=12  max=115
    deepest 12: 7, 7, 7, 7, 7, 8, 8, 9, 9, 9, 12, 115

The rank-115 pick is the one NEU-1135 honoured at rank 43:

    rank 115, score 0.500, set size 130
    headline: Matt Damon Describes His Role in The Daniels' New Sci-Fi Movie as
              'The Breakfast Club' Meets 'Inception' Meets Anime Meets John Oliver
    linked film: Untitled Daniels Event Film   (linked 2026-07-25, roster-era)

The catalog grew 3.6x and the pick fell 72 places. That is what "Untitled" titles do: they carry
one distinctive token at most, so they score the 0.5 floor, and the selector breaks ties by
title, so "Untitled …" sorts to the bottom of every floor block it is in. **540 films now carry
such a title, 527 of them undated**, against 138 at NEU-1135.

## Current traffic — saturation, and the truncation check

### Threshold (uncapped)

| T | recall | picks | lost to T | zero-candidate | median | p90 | p99 | max | mean |
|---|---|---|---|---|---|---|---|---|---|
| 0.25 | 1.000 | 410 | 0 | 0 (0.0%) | 199 | 399 | 591 | 961 | 225.11 |
| 0.34 | 1.000 | 410 | 0 | 0 (0.0%) | 57 | 112 | 186 | 413 | 64.18 |
| 0.4 | 1.000 | 410 | 0 | 0 (0.0%) | 57 | 112 | 186 | 413 | 64.15 |
| 0.5 | 1.000 | 410 | 0 | 0 (0.0%) | 55 | 108 | 177 | 315 | 61.80 |
| 0.6 | 0.917 | 410 | 34 | 117 (2.3%) | 5 | 13 | 26 | 71 | 6.71 |
| 0.67 | 0.895 | 410 | 43 | 203 (4.0%) | 4 | 9 | 14 | 26 | 4.55 |
| 0.75 | 0.895 | 410 | 43 | 203 (4.0%) | 4 | 9 | 14 | 26 | 4.55 |
| 1.0 | 0.851 | 410 | 61 | 209 (4.1%) | 4 | 8 | 14 | 22 | 4.41 |

The recall column is circular here (every pick was offered at T=0.5 when it was made), so read
the *lost to T* column only for what T=0.6 would cost: 34 of 410 current links, 8.3%.

### Cap (T=0.5)

| K | recall | lost to cap | saturated | mean offered |
|---|---|---|---|---|
| 10 | 0.888 | 46 | 5082 (99.0%) | 9.98 |
| 20 | 0.939 | 25 | 4809 (93.7%) | 19.67 |
| 30 | 0.956 | 18 | 4246 (82.7%) | 28.59 |
| 40 | 0.973 | 11 | 3603 (70.2%) | 36.31 |
| **47** | **0.988** | **5** | **3089 (60.2%)** | **40.92** |
| 50 | 0.990 | 4 | 2865 (55.8%) | 42.68 |
| 60 | 0.993 | 3 | 2203 (42.9%) | 47.68 |
| 75 | 0.993 | 3 | 1418 (27.6%) | 52.97 |
| 100 | 0.998 | 1 | 664 (12.9%) | 57.92 |
| 108 | 1.000 | 0 | 500 (9.7%) | 58.84 |
| 115 | 1.000 | 0 | 394 (7.7%) | 59.46 |
| **119** | **1.000** | **0** | **344 (6.7%)** | **59.75** |
| 125 | 1.000 | 0 | 287 (5.6%) | 60.13 |
| 130 | 1.000 | 0 | 245 (4.8%) | 60.39 |
| 140 | 1.000 | 0 | 174 (3.4%) | 60.80 |
| 150 | 1.000 | 0 | 114 (2.2%) | 61.08 |
| 200 | 1.000 | 0 | 21 (0.4%) | 61.65 |
| 300 | 1.000 | 0 | 2 (0.0%) | 61.79 |

### Pick ranks — a mass at the cap

    n=410  median=3  p90=12  p95=26  p99=49  max=108
    deepest 12: 40, 41, 41, 42, 44, 44, 46, 49, 60, 76, 96, 108

Against the roster-era p99 of 12, this tail is heavy, and it bunches just under 47: seven picks
between 40 and 46. Links offered at rank 47 or better, re-ranked against a catalog that has kept
growing, sit at the cap's edge. The ones past it are the lower bound on today's loss. All five
are *Untitled James Bond Film*, at the bottom of their floor blocks:

| rank / set | linked | headline |
|---|---|---|
| 49 / 50 | 2026-11-21 | Prince Harry Approves of Robert Pattinson's Bond Casting |
| 60 / 64 | 2026-11-18 | Jeff Bezos Was 'Heavily Involved' in Casting Robert Pattinson as James Bond … |
| 76 / 80 | 2026-11-18 | Hollywood Reacts to Robert Pattinson's James Bond Casting … |
| 96 / 105 | 2026-11-18 | What Denis Villeneuve Was Looking for When Casting Robert Pattinson as His James Bond |
| 108 / 114 | 2026-11-18 | Jeff Bezos Describes How Amazon Decided On Robert Pattinson As The Next James Bond |

The upper bound is in the stories that never linked. Since 2026-10-20, 117 stories with
"Bond" or "007" in the headline were rejected `no-match`. Against today's index the Bond film
ranks 48–119 in **68** of them, so K=119 would offer it where K=47 does not. That is a ceiling,
not a count: the classifier also rejected the 45 where the film *was* offered, and the sampled
headlines run to retrospectives and fancasting ("All 5 Daniel Craig James Bond Movies Are Now
Streaming On Peacock").

## Threshold — T = 0.5 held

NEU-1135 held T at 0.5 because every value above it cost 18.4% of stories their candidates.
That reason is gone: the catalog has filled in, and T=0.6 now costs 2.5% (roster-era) and 2.3%
(current), and it would cut the mean offered set from 61 to under 7. On prompt size alone it
is the better trade.

**It is held for what it costs in links.** On this window's roster-era corpus T=0.6 loses both
picks that score the floor: *Untitled Daniels Event Film* and *The Housemaid's Secret* (from a
headline that calls it "'The Housemaid' Sequel"). The 45-day window adds a third, *Untitled
hybrid live-action Teenage Mutant Ninja Turtles*. On current traffic T=0.6 loses 34 of 410 links.
Placeholder titles and a sequel retitled from its announcement are exactly the undated
population this project exists to admit. A floor-scoring pick is a *ranking* problem, not a score problem, and
raising T answers it by discarding the film.

## The hard ceiling has gone slack

ADR-0010's amendment says the zero-candidate ceiling "has to sit below what a mis-set T would
produce or it cannot catch" it, and `health.py` asked this pass to re-check the margin. It no
longer holds: T=0.6 produces 2.3–2.5% and even T=1.0 only 4.1–4.6%, all under 0.10. The
ceiling now catches only an index that has broken outright.

**Held at 0.10 here, deliberately.** The obvious retune, a ceiling near 2%, sits 0.3pp under
T=0.6, and a hard breach fails the daily chain: at the 50-story minimum, one story in 50 without
candidates would abort a day's publishing. A guard for a mis-set T probably wants a different
signal (the mean offered set collapses about ninefold), which is a design change, not a constant.
Left as a follow-up rather than tuned under this ticket.

## The price of K = 119

| | K=47 | K=119 | change |
|---|---|---|---|
| mean candidates offered per story (current traffic) | 40.92 | 59.75 | +18.83 (+46%) |
| saturated stories | 60.2% | 6.7% | |
| link input tokens per call, production | 33,499 (measured mean, 2026-11-13 → 12-04) | ~47,500 (projected) | +42% |
| link input tokens per story | ~3,350 | ~4,750 | **+~1,400** |

**Production batches about 10 stories a call, not the code's 20.** Each link run's
`ingest.llm_call` rows number a tenth of its `run_retrieval_health.stories_retrieved` (e.g. 271
stories over 28 calls), so `LINK_BATCH_SIZE` is set to 10 in Coolify. Per story, that is
33.5k ÷ 10 ≈ 3,350 input tokens.

Only the candidate list grows with K. In the estimator's batch-10 call it is 91% of input (the
2,203-token instruction block is 7.7% and story text the rest), so input rises by
0.91 × 46% ≈ **42%**. The projection scales the measured 33.5k rather than quoting the
estimator, which reads ~56k for the same call: the link stage runs on
`deepseek-ai/DeepSeek-V4-Flash` via DeepInfra, whose tokenizer is not the one the
four-characters-per-token estimate approximates. Input is $0.52 of the stage's ~$0.54 a week
(11.5M input tokens at $0.09/MTok over 2026-11-16 → 11-30; output does not grow with K), so the
cost is about **+$0.22 a week**. The largest call in the window was 41k tokens, so the largest
ordinary call lands near 58k. The theoretical worst, ten stories each saturating at 119, is
about 92k, still inside a 128k context window.

The 92 tok/candidate NEU-1135 priced against was counted on Haiku's tokenizer and no longer
applies. `--count-tokens` counts against Anthropic's endpoint, so it was not used.

**What K=119 does not buy:** almost no prompt cost goes on the bulk. Uncapped, the mean offered
set is 61.80, so K=119 delivers 96.7% of it. K is back to being tail control, as it was at
NEU-1135.

## Warn rate — 0.05 → 0.18

The soft tier is calibrated against the **floor at the chosen K** (`test_health.py` pins the
reasoning): 1.8% at NEU-1088, 1.89% at NEU-1135, ~2.6–2.8x above it in both. At K=119 the floor
is **6.7%** on current traffic, and the grid read production at K=47 to within 1%, so expect
about that live. 5% would breach on every run, which is what it has done for 91 runs
straight and why nobody acted on it. **0.18 is 2.7x the floor.**

The cap tables say what that number is worth. Saturation is a poor proxy for loss: 60% of
stories saturate at K=47 while about 1% of picks sit past the cap. The breach is a schedule for
the next pass, not a loss alarm. The signal that has tracked loss is the pick-rank tail, and
this pass printed it for that reason.

## Why the deep picks exist — the tie-break

The selector orders candidates by score, then title, then id. Ties at the 0.5 floor are the
bulk of every large set, so a title's place in the alphabet decides its rank within one, and
"Untitled …" is near the end of the alphabet. Every pick past the cap in both corpora (six here,
seven over the 45-day windows) is a placeholder title scoring the floor. A tie-break that did not sort
placeholder titles last would bring these picks inside a much smaller K. That changes how
retrieval ranks candidates, which this ticket puts out of scope, so it is a follow-up and K is
set by the rule as it stands.

## Reproduce

    task shell
    python scripts/tune_retrieval.py --days 21 --until 2026-08-08T20:30:00+00:00 \
        --limits 10,20,30,40,45,47,50,60,75,100,112,115,119,125,150,200,300
    python scripts/tune_retrieval.py --days 21 --picks-linked-before none \
        --limits 10,20,30,40,45,47,50,60,75,100,108,115,119,125,130,140,150,200,300

The figures read from `ingest` rather than from the script (recorded saturation, call sizes,
spend, and the Bond stories) come from these queries against the same refreshed copy:

```sql
-- Recorded saturation and mean candidates by week.
select date_trunc('week', r.started_at)::date wk, sum(h.stories_retrieved) stories,
       round(100.0 * sum(h.saturated_stories) / sum(h.stories_retrieved), 1) sat_pct,
       round((sum(h.mean_candidates * h.stories_retrieved) / sum(h.stories_retrieved))::numeric, 1) mean_c
from ingest.run_retrieval_health h join ingest.ingest_run r on r.id = h.run_id
where r.started_at >= '2026-10-01' group by 1 order by 1;

-- Link call size and spend; calls per run against stories retrieved (the batch size).
select count(*), avg(input_tokens), sum(input_tokens), sum(output_tokens), sum(cost_usd)
from ingest.llm_call where stage = 'link' and created_at >= '2026-11-16' and created_at < '2026-11-30';
select h.run_id, h.stories_retrieved, count(c.*) calls
from ingest.run_retrieval_health h join ingest.llm_call c on c.run_id = h.run_id and c.stage = 'link'
where h.created_at >= '2026-11-25' group by 1, 2;

-- Bond stories since 2026-10-20 by outcome (117 rejected no-match, 34 linked to the Bond film).
select s.link_status, s.link_note, f.title, count(*)
from news.story s left join catalog.film f on f.id = s.film_id
where coalesce(s.published_at, s.fetched_at) >= '2026-10-20'
  and (s.title ilike '%james bond%' or s.title ilike '%007%' or s.title ~* '\mbond\M')
group by 1, 2, 3 order by 4 desc;
```

The 68 is the Bond film's rank in each of those 117 `no-match` stories, taken with
`select_candidates(index, headline=…, dek=story_dek(story), threshold=0.5, limit=10**9)`
against the index `build_candidate_index` builds: 45 at ≤47, 68 at 48–119, 3 past 119, 1 not
retrieved.
