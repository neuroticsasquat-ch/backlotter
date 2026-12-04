# Placeholder tie-break — 2026-12-04 (four windows)

> NEU-2779. NEU-2742 found that every pick ranking past K=47 was a placeholder title scoring the
> 0.5 floor, sunk by the alphabetical tie-break. This note measures the fix, which ranks
> placeholder titles first among tied scores, and re-derives K under it.
> **Outcome: K 119 → 47, warn rate 0.18 → 0.75, T held at 0.5.**
>
> Same prod-refreshed copy as NEU-2742 (2026-12-04 02:30 UTC), same index: 9,765 active
> films, 533 of them placeholders by `IndexedFilm.is_placeholder` (NEU-2742's 540 counted
> "Untitled …" titles across the whole catalog, inactive films included). Same four windows:
> roster-era 21 and 45 days ending at the 2026-08-08 20:30 cutover, and current traffic 21 and
> 45 days ending at the run.
> Before figures are NEU-2742's (`2026-12-04-neu-2742-retrieval-tuning-{21d,45d}.md`). Its
> current-traffic windows ended at 02:25 and held 410 and 835 picks; these ended at 05:25 and
> hold 409 and 834, one story having slid out of each. The order probe below re-sorted both
> orders over the same windows and reproduces both deepest picks (108 before, 43 after).

## The answer

| Window | Picks | Deepest pick before | Deepest pick after | Lost at K=47 before | Lost at K=47 after |
|---|---|---|---|---|---|
| Roster-era, 21 days | 115 | 115 | **21** | 1 | **0** |
| Roster-era, 45 days | 190 | 115 | **21** | 1 | **0** |
| Current traffic, 21 days | 409 | 108 | **43** | 5 | **0** |
| Current traffic, 45 days | 834 | 108 | **43** | 6 | **0** |

"Picks" counts the links that cleared T=0.5 against today's index. *Untitled Daniels Event
Film* moves from rank 115 to 21. Every *Untitled James Bond Film* link moves from 49–108 to 14
or better. No placeholder pick ranks past 21 in any window.

## Which order

Four orders inside a score tie were compared by a probe that re-sorted each story's full
candidate set (scratch script, not committed; the shipped order is reproduced by
`scripts/tune_retrieval.py` below).

| Order inside a tie | Roster-era 45d: p99 / max | Current 45d: p99 / max |
|---|---|---|
| Title, then id (before) | 30 / 115 | 44 / 108 |
| Matched-token count, then title | 10 / 30 | 22 / 49 |
| **Placeholder first, then title** | **12 / 21** | **14 / 43** |
| Matched-token count, then placeholder | 10 / 22 | 14 / 44 |

Matched-token count is what the ticket's first candidate reduces to: within one story the
headline's token count is constant, so "share of the headline explained" orders the same way.
It fails on the Bond picks. They clear T through the alternative title *Bond 26*, one token of
two, so they tie with every other one-token floor match and stay at 47–49. Adding it ahead of
the placeholder flag gains nothing over the flag alone.

The shipped order is score, then placeholder first, then title, then id. It is deterministic.
A placeholder never outranks a better score, and only the primary title decides it, because an
alternative title reading "Untitled …" is someone's label for a film that has a name.

The ticket's version of the flag applied only "when <Name> is in the headline". The shipped
flag has no such condition. Telling the name apart from the rest of a placeholder title needs a
word list ("Untitled", "Film", "Project" and "Event" are all significant tokens), and the
unconditional flag already loses no pick in any window. The cost is that a placeholder reaching
the floor on generic words alone ("event film") goes first in its tie. It still has to clear
T, and it can only displace other floor ties, which the cap is cutting anyway.

## What still ranks deep

With the placeholders fixed, the deepest picks are real titles that lose the alphabet at the
floor the same way. Current traffic, 45 days, ranks past 25 under the new order:

| Rank | Set | Film | Headline |
|---|---|---|---|
| 43 | 55 | *Ocean's Fourteen* | David Leitch Gives 'Ocean's 14' Update, … |
| 35 | 44 | *The Lüneburg Variant* | Sebastian Koch, Toni Servillo Set for Oscar Winner Gabriele Salvatores… |
| 35 | 42 | *The Lord of the Rings: The Hunt for Gollum* | Lord Of The Rings' Aragorn Is Entering An Entirely New Era In 2027… |
| 33 | 47 | *Snoopy Unleashed* | Peanuts Revisits One Of Snoopy's Most Devastating Moments In New 2027… |

All four scored the 0.5 floor and ranked about where they did before (42, 32, 35 and 33).

## K = 47

The rule is the deepest pick plus the named margin of 4. The roster-era picks alone give K=25
(21 + 4). At K=25 current traffic loses the four links above (1 of 409 over 21 days, 4 of 834
over 45). NEU-2742 counted current links past K as losses when it raised K for the Bond picks,
so the same standard holds here: **K = 43 + 4 = 47**, which loses none in any window.

| K | Roster 21d lost | Roster 45d lost | Current 21d lost | Current 45d lost | Current 21d saturated | Current 21d mean offered |
|---|---|---|---|---|---|---|
| 25 | 0 | 0 | 1 | 4 | 88.7% | 24.26 |
| 35 | 0 | 0 | 1 | 1 | 76.6% | 32.60 |
| 43 | 0 | 0 | 0 | 0 | 65.8% | 38.37 |
| **47** | **0** | **0** | **0** | **0** | **60.2%** | **40.92** |
| 119 | 0 | 0 | 0 | 0 | 6.7% | 59.77 |

## Cost

Mean offered falls from 59.77 to 40.92 candidates a story (−31%). K=47 is the K production ran
until NEU-2742, where the link stage measured 33.5k input tokens a call at batch 10; K=119 was
projected at ~47.5k. So link input falls about 30%, returning about 1,400 input tokens a story
and the ~$0.22 a week NEU-2742 added, on DeepSeek-V4-Flash.

## The warn rate: 0.18 → 0.75

| Window | Saturated at K=47 |
|---|---|
| Roster-era, 21 days | 62.2% |
| Roster-era, 45 days | 63.9% |
| Current traffic, 21 days | **60.2%** |
| Current traffic, 45 days | 59.8% |

At K=47 most stories have more floor-tie candidates than the cap, and what the cap discards is
sorted behind the picks. A ~2.7x margin over a 60% floor does not exist, so the tier becomes a
drift alarm above the readings: 0.75 is 15pp over the current 21-day reading and 11pp over the
highest window. It fires once the floor block has outgrown three quarters of stories. It is not a
count of lost links; the pick-rank tail is.

## Deploy

Merging ships neither value. Both Coolify resources (API `backlotter-backend` and
`backlotter-worker`) hold UI entries of 119 and 0.18 from NEU-2742, and those reach the
containers. Change both to 47 and 0.75, redeploy, and confirm with `printenv`. Expect live
saturation near 60%, under 75%.

## Reproduce

    task shell
    python scripts/tune_retrieval.py --days 21 --until 2026-08-08T20:30:00+00:00 --thresholds 0.5 \
        --limits 10,20,25,30,35,40,43,45,47,50,60,100,119 --limit 47
    python scripts/tune_retrieval.py --days 45 --until 2026-08-08T20:30:00+00:00 --thresholds 0.5 \
        --limits 10,20,25,30,35,40,43,45,47,50,60,100,119 --limit 47
    python scripts/tune_retrieval.py --days 21 --picks-linked-before none --thresholds 0.5 \
        --limits 10,20,25,30,35,40,43,45,47,50,60,100,119 --limit 47
    python scripts/tune_retrieval.py --days 45 --picks-linked-before none --thresholds 0.5 \
        --limits 10,20,25,30,35,40,43,45,47,50,60,100,119 --limit 47
