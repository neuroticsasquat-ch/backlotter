# Rule verdicts — 2026-12-10 (tuning)

> NEU-2949. The rule in `src/upmovies/link/rule.py` was tuned on the tuning weeks and frozen
> at commit **`2d52f4b759aa0f66bfed7cdd0a27902f2bda270f`**
> (`feat(link): tune the rule on the tuning set and freeze it (NEU-2949)`).
> **`--split holdout` has not been run.** Every figure below is from weeks 1–9 only.
>
> **Outcome on the tuning weeks:** the reject side clears both of its bars, link survival
> 0.991 and coverage 0.592. The link side fails both, full precision 0.929 and coverage
> 0.330. Expect the hold-out to show the same: the link side is not expected to pass.
> A rule now decides 57.5% of stories, against 4.9% for the starting rule.

This is the draft of the M1 note (spec §4.7). The gate ticket adds the hold-out figures, the
adjudicated disagreements and the undecided-sample count.

## Window

Local copy refreshed from production through 2026-12-11 01:00 UTC. Thirteen complete
Monday-to-Sunday UTC weeks end before the refresh; the tuning set is weeks 1–9, `fetched_at`
in [2026-09-07, 2026-11-09). The hold-out, [2026-11-09, 2026-12-07), was not read.

**15,612 stories scored**, 1,183 of them model links and 14,429 model rejections. 301 were
excluded (below). Candidates at the production T=0.5, K=47.

The figures are **unadjudicated**: with no `--rulings`, the model verdict is the truth for
every story. They are fit for tuning, not for the gate (spec §4.4).

## The figures

`scripts/measure_rule_verdicts.py --split tuning --fixture`, run at the freezing commit. The
starting rule is `rule.py` as NEU-2947 left it (`05213a3`), run through the same harness with
`decide` swapped in, so both columns see the same candidates. The first column is the
starting rule on the harness as it stood before this ticket's replay correction (below).

| side | figure | starting rule, old replay | starting rule | frozen rule | bar |
|---|---|---|---|---|---|
| reject | link survival | 0.987 (1168/1183) | 1.000 (1183/1183) | **0.991 (1172/1183)** | ≥ 0.99 |
| reject | coverage | 0.074 (1068/14429) | 0.050 (727/14429) | **0.592 (8549/14429)** | ≥ 0.50 |
| link | identity precision | 0.810 (34/42) | 0.837 (36/43) | **0.929 (390/420)** | reported |
| link | full precision | 0.810 (34/42) | 0.837 (36/43) | **0.929 (390/420)** | ≥ 0.98 |
| link | coverage | 0.029 (34/1183) | 0.030 (36/1183) | **0.330 (390/1183)** | ≥ 0.50 |
| — | decided share | 0.072 (1125/15612) | 0.049 (770/15612) | **0.575 (8980/15612)** | reported |

Identity and full precision coincide because the truth is the model verdict: a model link
is by construction a link on news value, so a rule link that names the model's film is
right on both counts. Adjudication is what can pull them apart.

### Frozen rule × model

| rule \ model | link | reject | total |
|---|---|---|---|
| link | 395 | 25 | 420 |
| reject | 11 | 8549 | 8560 |
| undecided | 777 | 5855 | 6632 |
| total | 1183 | 14429 | 15612 |

Of the 395 stories both linked, 5 named a different film. 41 disagreements in all.

### Starting rule × model

| rule \ model | link | reject | total |
|---|---|---|---|
| link | 36 | 7 | 43 |
| reject | 0 | 727 | 727 |
| undecided | 1147 | 13695 | 14842 |
| total | 1183 | 14429 | 15612 |

## The frozen rule

Each rule has a stable name, which the verdict carries in `rule`. In order:

| rule | outcome | fires on (tuning) |
|---|---|---|
| `no-candidates` | reject | 0 |
| `quoted-title+person` | link | 420 |
| `no-credible-mention` | reject | 8,560 |
| `none` | undecided | 6,632 |

- **`quoted-title+person`** links when exactly one candidate has a title the story quotes
  and a person match (director or billed cast), and the headline trips neither news-value
  veto: `speech` ("X Says …", "Y Teases …") or `coverage` (a review, red-carpet photos, box
  office, a lineup, an obituary).
- **`no-credible-mention`** rejects when no candidate has a credible mention: a title of two
  or more tokens; a quoted title; a one-token title that is cued by a film noun or a
  possessive, or stands alone capitalized in the dek; the name inside a placeholder title;
  a franchise prefix; or a person. A bare one-token title ("After", "October") is found and
  discounted, and the rejection's evidence names it.

The starting rule linked on any title of two tokens plus a person, and rejected only when no
title and no person matched at all (`title+person`, `no-title-no-person`).

### What tuning tried

On the corrected replay, each change measured on its own:

- **Reject side.** Dropping one-token titles as credible mentions is what moved coverage,
  from 0.050 to about 0.6. Cues and the lone-capital test put back the one-token titles the
  model linked on: without them survival fell below 0.98. Two more signals, a title read
  as a collection name and a numbered sequel, saved no links once the rest were in and were
  dropped. A signal that took a title's first two tokens as a mention saved 2 links for
  0.098 of coverage, and was rejected. So were treating any capitalized dek word as a cue,
  and requiring the mention in both headline and dek: each cost more coverage than it saved.
- **Link side.** A quoted title alone linked at precision 0.441. Any two-token title plus a
  person reached 0.813. The quoted title plus a person, with the two vetoes, is the best
  point found: 0.929 here. Vetoes for list pieces and for direct-address headlines added
  nothing. No variant came near 0.98 at any coverage, and no variant reached a coverage of
  0.5 at all.

### The links it loses

The frozen rule rejects 11 of the 1,183 model links. Seven name the film only through world
knowledge, three name a one-token title among capitalized words the cues do not separate,
and one was never offered:

| model's film | what the story says |
|---|---|
| *Untitled How the Grinch Stole Christmas Sequel* | "The Grinch 2: Saving Christmas" |
| *Godzilla x Kong: Supernova* | "New Godzilla Movie" |
| *Dunwich* | "H.P. Lovecraft Meets Se7en" |
| *Escape from New York* | "Cult '80s Horror Classic … Remake" |
| *Evil Dead Wrath* | "Evil Dead Return" |
| *Charlie vs. the Chocolate Factory* | "Charlie And The Chocolate Factory Returns" |
| *Traveler's Hell* | ‘Traveller’s Hell’, spelled differently |
| *Cowboy* | "Epic New Cowboy Western" |
| *X-Men* | "Iconic X-Men Villain" |
| *Highlander* | "The Original Highlander" |
| (not offered) | the *Hunchback of Notre Dame* story, one of the 3 below |

Catching the middle three means trusting a capitalized one-token title among capitalized
words, which is the signal tuning rejected for costing coverage.

## The replay correction

The harness replays each story against the catalog the link stage saw. As NEU-2947 built it,
it rewound release dates to the story's `fetched_at` day but read today's film status, and
dropped films ingested after the fetch day. **396 of the 1,183 model links named a film the
replay never offered**, so the rule was being scored on candidate sets the model never had.
Each step below narrowed that:

| replay | model links whose film the replay never offered |
|---|---|
| as of the `fetched_at` day, today's status (NEU-2947) | 396 |
| status rewound from `catalog.film_field_change` to the fetch day | 181 |
| index as of the `linked_at` day instead, rewound to the end of that day | 15 |
| rewound to the start of that day's link run (its first `linked_at`) | 3 |
| films ingested after that instant dropped too (as frozen) | 3 |

The status rewind is the one the user chose (rewind status, harness only):
`build_candidate_index(history_at=…)` reads status and release date as of an instant from
`film_field_change`, and only the harness passes it. Production, `validate_linking` and the
labeling scripts are unchanged.

**Going further than that choice:** the replay also indexes as of the day the story was
*linked* (`linked_at`), not fetched, and cuts at the start of that day's link run rather than
at a day boundary. A story is often fetched one day and linked the next morning, after the
daily chain has ingested the film it reports, and TMDB status changes land minutes into a
run. An admin unlink rewrites `linked_at`, so those stories do not count toward a run's start.
The spec's §4.3 *Candidates* bullet is amended to match. This was not put to the user
separately; it is flagged here for review.

The rest is config drift no history records, chiefly which statuses a run admitted: a
`Rumored` film the link stage of the day offered is not active in today's catalog config.

## Excluded

| why | stored note | stories |
|---|---|---|
| an admin unlinked the model's link | `manual-unlink` | 1 |
| cluster stage nulled the model's link | `off-topic` | 171 |
| cluster stage nulled the model's link | `stale-stage:*` | 106 |
| cluster stage nulled the model's link | `release-date-unchanged` | 12 |
| cluster stage nulled the model's link | `casting-recorded` | 5 |
| cluster stage nulled the model's link | `release-date-restated` | 2 |
| cluster stage nulled the model's link | `release-date-uncorroborated` | 1 |
| no model verdict | `no-decision` | 3 |
| **total** | | **301** |

## Fixture check

`tests/fixtures/link/validation_set.json`, 861 items against the catalog as of 2026-08-08;
314 `about` items left out because that catalog does not index their film. Secondary, not
gated (spec §4.4).

| side | figure | starting rule | frozen rule | bar |
|---|---|---|---|---|
| reject | link survival | 0.953 (101/106) | 0.915 (97/106) | ≥ 0.99 |
| reject | coverage | 0.577 (436/755) | 0.689 (520/755) | ≥ 0.50 |
| link | identity precision | 0.966 (56/58) | 0.950 (19/20) | reported |
| link | full precision | 0.517 (30/58) | 0.500 (10/20) | ≥ 0.98 |
| link | coverage | 0.283 (30/106) | 0.094 (10/106) | ≥ 0.50 |
| — | decided share | 0.580 (499/861) | 0.638 (549/861) | reported |

The fixture disagrees with production on the reject side: 9 of its 106 links lost against 11
of 1,183. The fixture is August's roster-era traffic, hand-labeled, with a third of its
`about` items outside the catalog; its truth is not the model's. It does not gate.

## Hold-out

Run by NEU-2950 against this commit, with every disagreement adjudicated: see
[`2026-12-11-neu-2950-rule-verdicts.md`](2026-12-11-neu-2950-rule-verdicts.md). A change to
`rule.py` after that voids the result (spec §4.3).

## Reproduce

In the backend container, on a copy refreshed through 2026-12-11 01:00 UTC:

```
python scripts/measure_rule_verdicts.py --split tuning --out /tmp/rv-frozen --fixture
```

The starting-rule column swaps `measure_rule_verdicts.decide` for `rule.decide` at `05213a3`
before calling `main()`.
