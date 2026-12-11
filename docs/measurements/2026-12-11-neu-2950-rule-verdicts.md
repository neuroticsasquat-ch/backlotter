# Rule verdicts — 2026-12-11 (hold-out, the M1 gate)

> NEU-2950. The rule frozen by NEU-2949 at commit
> **`2d52f4b759aa0f66bfed7cdd0a27902f2bda270f`** was run once over the hold-out weeks. Every
> disagreement was then ruled on by hand, and the bars were scored with those rulings
> (`tests/fixtures/link/rule_verdict_rulings.json`). `src/upmovies/link/rule.py` has not
> changed since that commit.
>
> **The reject side passes:** link survival 0.997 and coverage 0.599.
> **The link side fails both of its bars:** full precision 0.929 and coverage 0.253.
> **NER does not open:** 17 of the 100 sampled undecided stories would become decidable with
> person and organisation spans, against a bar of 25.
> The decision is recorded in
> [ADR-0033](../adr/0033-a-rule-may-reject-a-story-only-the-model-links-one.md).

This is the M1 note (spec §4.7). How the rule was tuned, and the replay it is measured on,
are in the [tuning note](2026-12-10-neu-2949-rule-verdicts.md).

## Window

This is the local copy refreshed from production through 2026-12-11 01:00 UTC, the same
copy the tuning note used. Its 13 complete Monday-to-Sunday UTC weeks run from 2026-09-07 to
2026-12-07. The hold-out is weeks 10–13: `fetched_at` in [2026-11-09, 2026-12-07).

- **6,906 stories scored.** 608 were model links and 6,298 model rejections.
- **120 excluded** (below).
- Candidates at the production T=0.5 and K=47, from the catalog as its day's link run read
  it.

## The frozen rule

`rule.py` at `2d52f4b`. In order:

| rule | outcome | fires on (hold-out) |
|---|---|---|
| `no-candidates` | reject | 0 |
| `quoted-title+person` | link | 168 |
| `no-credible-mention` | reject | 3,769 |
| `none` | undecided | 2,969 |

- **`quoted-title+person`** links a story when three things hold:
  - exactly one candidate has a title the story quotes;
  - that candidate also has a person match (its director or billed cast);
  - the headline trips neither news-value veto (`speech` or `coverage`).
- **`no-credible-mention`** rejects a story when no candidate has a credible mention.

The tuning note defines both in full.

## Rule × model

| rule \ model | link | reject | total |
|---|---|---|---|
| link | 150 | 18 | 168 |
| reject | 4 | 3,765 | 3,769 |
| undecided | 454 | 2,515 | 2,969 |
| total | 608 | 6,298 | 6,906 |

Of the 150 stories both linked, 1 named a different film. That makes **23 disagreements**,
and every one was ruled on (RV-7).

## The rulings

| rule | model | stories | ruled as the rule had it | ruled as the model had it | ruled a link to a third film |
|---|---|---|---|---|---|
| link | reject | 18 | 7 | 8 | 3 |
| reject | link | 4 | 2 | 2 | 0 |
| link | link, another film | 1 | 0 | 1 | 0 |
| **total** | | **23** | **9** | **11** | **3** |

The rulings moved 8 stories from rejection to link, giving 616 true links and 6,290 true
rejections:
- 10 model rejections were ruled links: 7 to the rule's film and 3 to a third film.
- 2 model links were ruled rejections.

No ruling recorded the film a rejected story was about (`identity_film_id`), so identity
precision below equals full precision. That **understates it by one story**: the *Dune:
Part Three* first-reactions story was ruled a rejection on news value alone, and counting it
gives 0.935 (157/168). Identity precision is reported, not gated.

## The figures

`scripts/measure_rule_verdicts.py --split holdout --rulings
tests/fixtures/link/rule_verdict_rulings.json --fixture`, at `2d52f4b`'s rule. The first column
treats the model verdict as the truth for every story. That is how the hold-out was read the
first time, to build the review page.

| side | figure | unadjudicated | **adjudicated** | bar | |
|---|---|---|---|---|---|
| reject | link survival | 0.993 (604/608) | **0.997 (614/616)** | ≥ 0.99 | ✓ |
| reject | coverage | 0.598 (3765/6298) | **0.599 (3767/6290)** | ≥ 0.50 | ✓ |
| link | identity precision | 0.887 (149/168) | **0.929 (156/168)** | reported | |
| link | full precision | 0.887 (149/168) | **0.929 (156/168)** | ≥ 0.98 | ✗ |
| link | coverage | 0.245 (149/608) | **0.253 (156/616)** | ≥ 0.50 | ✗ |
| — | decided share | 0.570 (3937/6906) | **0.570 (3937/6906)** | reported | |

- **Reject side: passes.** It clears both bars. Survival leaves room for 6 lost links in 616,
  and the rule lost 2. Coverage clears its bar by 0.099.
- **Link side: fails.** It misses both bars. Coverage can't pass whatever the precision:
  the rule links only 168 stories, so even if every one of them were right, coverage would be
  168/616 = 0.273.

These hold-out figures agree with the tuning weeks: survival 0.991 and coverage 0.592 there,
full precision 0.929 and link coverage 0.330.

### The links the reject side loses

| true film | what the story says |
|---|---|
| *Avengers: Doomsday* | "Marvel's Original Doom & Kang Avengers Villain Plans Confirmed By Kevin Feige" |
| *The Chosen Crucifixion* | "'The Chosen' Reveals Brutal 'Crucifixion' Trailer for Big-Screen Season 6 Finale" |

Neither story names its film in a form the rule counts as a credible mention. One gives the
title only as a fragment ("Avengers"). The other splits it across two quoted phrases.

### The 12 rule links ruled wrong

| why | stories |
|---|---|
| A **numbered sequel's** title matched a mention of the original or of another film: *Untitled Michael Sequel* ("Michael 2") ×3, *Maharaja 2*, *The Great Reset* ("The Awakening 2"), *The Batman: Part II* ×2 (stories about Robert Pattinson as Bond), *Riam Fighting Angel 2* | 8 |
| The right film, but the story is **not news** about it: *Dune: Part Three* (first reactions) | 1 |
| A **wrong film** shared a person with the story: *THE FURTHER MIS-ADVENTURES OF CLIFF BOOTH* for a Brad Pitt Bond story, *Dune: Part Three* for a Villeneuve Bond story, *The Haunting of Hotel Transylvania* for an awards-jury story that quotes it only as a juror's credit | 3 |

Most of the misses come from the numeral: significant-token matching drops a sequel's
number, so its title matches its predecessor's. Fixing that would raise precision. Coverage
would stay below 0.273, so it would not make the link side pass.

## The undecided sample

100 of the 2,969 undecided hold-out stories were drawn with seed 2947. For each one, the
user answered one question: would this story become decidable if the rule also had the
person and organisation names in its text?

**17 of 100 answered yes.** The NER milestone opens at 25 or more (RV-13), so it does not
open.

## Excluded

These stories have no model verdict that can be scored. They are counted and never scored
(spec §4.3).

| why | stored note | stories |
|---|---|---|
| cluster stage nulled the model's link | `off-topic` | 65 |
| cluster stage nulled the model's link | `stale-stage:*` | 44 |
| cluster stage nulled the model's link | `release-date-unchanged` | 6 |
| cluster stage nulled the model's link | `casting-recorded` | 4 |
| no model verdict | `no-decision` | 1 |
| **total** | | **120** |

## Fixture check

`tests/fixtures/link/validation_set.json` has 861 items, scored against the catalog as of
2026-08-08. 314 `about` items are left out because that catalog does not index their film.
This check is secondary and does not gate (spec §4.4). The figures are unchanged from the
tuning note.

| side | figure | frozen rule | bar |
|---|---|---|---|
| reject | link survival | 0.915 (97/106) | ≥ 0.99 |
| reject | coverage | 0.689 (520/755) | ≥ 0.50 |
| link | identity precision | 0.950 (19/20) | reported |
| link | full precision | 0.500 (10/20) | ≥ 0.98 |
| link | coverage | 0.094 (10/106) | ≥ 0.50 |
| — | decided share | 0.638 (549/861) | reported |

On the fixture, the reject side loses 9 of its 106 links. The tuning note explains why the
fixture's truth is not the model's: it is August's hand-labelled traffic, and a third of its
`about` items fall outside the catalog. It does not gate. The production hold-out does.

## Limits

- **One adjudicator.** Every ruling is one person's. Where a ruling overturned the model on
  news value, the scoring follows the ruling. Two *Dune: Part Three* prank stories were ruled
  links, for example, and its first-reactions story a rejection.
- **The replay is not the day's run.** Config drift that no history records, such as which
  statuses a run admitted, is not replayed. The tuning note's replay section describes this.
  Adjudication absorbs the difference for the stories that disagree.

## Reproduce

In the backend container, on a copy refreshed through 2026-12-11 01:00 UTC, with `rule.py` as
of `2d52f4b`:

```
python scripts/measure_rule_verdicts.py --split holdout \
    --rulings tests/fixtures/link/rule_verdict_rulings.json --out /tmp/rv-holdout --fixture
```

Without `--rulings`, the run gives the unadjudicated column above. It also gives the
`disagreements.json` and `undecided_sample.json` that the review page was built from:

```
python scripts/build_rule_verdict_review.py --in /tmp/rv-holdout \
    --window "hold-out, weeks 10–13: fetched_at in [2026-11-09, 2026-12-07) UTC" \
    --rule-commit 2d52f4b759aa0f66bfed7cdd0a27902f2bda270f > htmlcov/rule-verdict-review.html
```
