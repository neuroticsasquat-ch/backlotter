# Retrieval tuning — 2026-12-04 (45-day windows)

> NEU-2742, **the confirmation grid**, not the decision grid. Its job is the two-window rule
> NEU-1088 set: the deepest-pick rank is the one number a short window can get wrong by luck,
> so it is checked against more traffic before K is set from it.
> **It agrees: rank 115 in both roster-era windows**, the same pick, and the current-traffic
> windows agree with each other at rank 108.
>
> Decision grid and the full argument: `2026-12-04-neu-2742-retrieval-tuning-21d.md`.
> Same prod-refreshed copy (2026-12-04 02:30 UTC), same index: 9,765 active films.

## The answer, confirmed

**Saturation at K=47 loses 1 of 191 roster-era picks over 45 days** (rank 115, *Untitled Daniels
Event Film*), and **6 of the 838 links made in the last 45 days now rank past 47**, all six
*Untitled James Bond Film*. K=119 loses none in either corpus.

Unlike NEU-1135's 45-day window, these windows' story mixes are comparable to the 21-day ones,
since the catalog's size dominates set size now: mean offered at K=47 is 41.52 (roster-era) and
40.92 (current) here, against 41.13 and 40.92 in the 21-day windows. The saturation columns can
be read across.

## Roster-era corpus (2026-06-24 → 2026-08-08 20:30)

7,731 stories, **191 picks** still in the active catalog. One pick linked after the cutover was
excluded; swept on its own as the control it comes back at recall 1.000.

### Threshold (uncapped)

| T | recall | picks | lost to T | zero-candidate | median | p90 | p99 | max | mean |
|---|---|---|---|---|---|---|---|---|---|
| 0.25 | **0.995** | 191 | 1 | 0 (0.0%) | 210 | 400 | 576 | 889 | 230.92 |
| 0.34 | **0.995** | 191 | 1 | 0 (0.0%) | 60 | 115 | 181 | 380 | 66.56 |
| 0.4 | **0.995** | 191 | 1 | 0 (0.0%) | 60 | 115 | 181 | 379 | 66.52 |
| 0.5 | **0.995** | 191 | 1 | 0 (0.0%) | 58 | 111 | 173 | 286 | 64.09 |
| 0.6 | **0.979** | 191 | 4 | 186 (2.4%) | 6 | 13 | 24 | 69 | 6.72 |
| 0.67 | **0.948** | 191 | 10 | 332 (4.3%) | 4 | 8 | 14 | 26 | 4.48 |
| 0.75 | **0.948** | 191 | 10 | 332 (4.3%) | 4 | 8 | 14 | 25 | 4.48 |
| 1.0 | **0.921** | 191 | 15 | 339 (4.4%) | 4 | 8 | 13 | 24 | 4.35 |

### Cap (T=0.5)

Deepest pick that cleared T=0.5: **rank 115**.

| K | recall | lost to cap | saturated | mean offered |
|---|---|---|---|---|
| 10 | 0.979 | 3 | 7659 (99.1%) | 9.98 |
| 20 | 0.984 | 2 | 7296 (94.4%) | 19.71 |
| 30 | 0.990 | 1 | 6557 (84.8%) | 28.72 |
| 40 | 0.990 | 1 | 5643 (73.0%) | 36.68 |
| **47** | **0.990** | **1** | **4942 (63.9%)** | **41.52** |
| 60 | 0.990 | 1 | 3623 (46.9%) | 48.81 |
| 100 | 0.990 | 1 | 1084 (14.0%) | 60.06 |
| 112 | 0.990 | 1 | 726 (9.4%) | 61.47 |
| **115** | **0.995** | **0** | 641 (8.3%) | 61.74 |
| **119** | **0.995** | **0** | **564 (7.3%)** | **62.05** |
| 125 | 0.995 | 0 | 448 (5.8%) | 62.46 |
| 150 | 0.995 | 0 | 181 (2.3%) | 63.41 |
| 200 | 0.995 | 0 | 38 (0.5%) | 63.96 |
| 300 | 0.995 | 0 | 0 (0.0%) | 64.09 |

### Pick ranks

    n=190  median=3  p90=7  p95=8  p99=30  max=115
    deepest 12: 8, 8, 8, 8, 8, 8, 9, 9, 9, 12, 30, 115

Rank 30 is *Untitled hybrid live-action Teenage Mutant Ninja Turtles* (score 0.500, set 32,
linked 2026-06-30), inside K either way. Rank 115 is the Daniels pick the 21-day note describes.
The longer window adds no third deep pick: the outlier is still one story, and the rule honours
it for the reason NEU-1135 gave, now with 527 undated placeholder titles behind it.

## Current traffic (2026-10-20 → 2026-12-04)

11,251 stories, 838 picks, every one retrieval-authored (`--picks-linked-before none`), so recall
here is a truncation check, not a measurement.

### Threshold (uncapped)

| T | recall | picks | lost to T | zero-candidate | median | p90 | p99 | max | mean |
|---|---|---|---|---|---|---|---|---|---|
| 0.25 | 0.996 | 838 | 3 | 0 (0.0%) | 198 | 400 | 593 | 961 | 224.34 |
| 0.34 | 0.996 | 838 | 3 | 0 (0.0%) | 56 | 111 | 184 | 413 | 63.62 |
| 0.4 | 0.996 | 838 | 3 | 0 (0.0%) | 56 | 111 | 184 | 413 | 63.59 |
| 0.5 | 0.996 | 838 | 3 | 0 (0.0%) | 54 | 107 | 175 | 315 | 61.22 |
| 0.6 | 0.940 | 838 | 50 | 267 (2.4%) | 5 | 13 | 25 | 71 | 6.59 |
| 0.67 | 0.918 | 838 | 69 | 437 (3.9%) | 4 | 8 | 14 | 26 | 4.46 |
| 0.75 | 0.918 | 838 | 69 | 437 (3.9%) | 4 | 8 | 14 | 26 | 4.46 |
| 1.0 | 0.879 | 838 | 101 | 446 (4.0%) | 4 | 8 | 13 | 22 | 4.33 |

T=0.6 would cost 47 more of 838 current links (5.6%), on top of the three already below 0.5
against today's index. Same conclusion as the 21-day window: T holds.

### Cap (T=0.5)

Rows at 108–119 and 130 come from a fine re-run minutes later, whose window had slid by one
story (11,250); the K=47 row is the fine run's too (the coarse run read 6,725). No conclusion
moves on a story.

| K | recall | lost to cap | saturated | mean offered |
|---|---|---|---|---|
| 10 | 0.909 | 73 | 11133 (99.0%) | 9.97 |
| 20 | 0.953 | 36 | 10520 (93.5%) | 19.68 |
| 30 | 0.968 | 24 | 9338 (83.0%) | 28.59 |
| 40 | 0.982 | 12 | 7886 (70.1%) | 36.32 |
| **47** | **0.989** | **6** | **6724 (59.8%)** | **40.92** |
| 50 | 0.992 | 4 | 6217 (55.3%) | 42.67 |
| 60 | 0.993 | 3 | 4752 (42.2%) | 47.59 |
| 100 | 0.995 | 1 | 1389 (12.3%) | 57.56 |
| 108 | 0.996 | 0 | 1063 (9.4%) | 58.43 |
| 115 | 0.996 | 0 | 836 (7.4%) | 59.03 |
| **119** | **0.996** | **0** | **731 (6.5%)** | **59.31** |
| 125 | 0.996 | 0 | 594 (5.3%) | 59.67 |
| 130 | 0.996 | 0 | 492 (4.4%) | 59.92 |
| 150 | 0.996 | 0 | 237 (2.1%) | 60.56 |
| 200 | 0.996 | 0 | 44 (0.4%) | 61.10 |
| 300 | 0.996 | 0 | 2 (0.0%) | 61.22 |

### Pick ranks

    n=835  median=3  p90=10  p95=15  p99=44  max=108
    deepest 12: 41, 41, 42, 44, 44, 46, 49, 50, 60, 76, 96, 108

The six past 47 are the 21-day window's five and one more (rank 50, a 52-film set, "James Bond
Surprise: Robert Pattinson Screen Tested to Play 007", linked 2026-11-07), all *Untitled James
Bond Film*.

## Saturation at K=119, both windows

| window | roster-era | current traffic |
|---|---|---|
| 21-day | 7.2% | **6.7%** |
| 45-day | 7.3% | 6.5% |

The warn rate is set from the current-traffic 21-day figure, as the decision grid. The other
three sit within 0.6pp of it, so 0.18 keeps at least a 2.4x margin over every reading here.

## Reproduce

    task shell
    python scripts/tune_retrieval.py --days 45 --until 2026-08-08T20:30:00+00:00 \
        --limits 10,20,30,40,45,47,50,60,75,100,112,115,119,125,150,200,300
    python scripts/tune_retrieval.py --days 45 --picks-linked-before none \
        --limits 10,20,30,40,45,47,50,60,75,100,108,115,119,125,130,140,150,200,300
