# Post-expansion re-measurement — 2026-12-02

> NEU-1091, the acceptance measurement for *backlotter: Undated Film Discovery*
> (`docs/specs/backlotter-undated-film-discovery-project-spec.md` §7.1), against the baseline
> NEU-970 and ADR-0004 recorded before the sweep went live.
> Taken against a prod-refreshed local database whose last run is **2026-11-13 23:00 UTC**:
> 12,681 films, 8,543 of them undated. The post-expansion window is **2026-08-15 → 2026-11-13**,
> 13 weeks, starting with the first sweep that ran with all three tranches open (directors 08-11,
> writers 08-12, top-5 cast 08-14). The baseline window is ADR-0004's, 2026-06-27 → 2026-08-05.
> "Production trade" is ADR-0004's phrase: the trade feeds except ScreenRant.
> Every measured number is printed by `2026-12-02-neu-1091-queries.sql`; the rows read by hand are
> in the four `2026-12-02-neu-1091-*.csv` files beside it.

## Outcome

| Question | Baseline | Post-expansion |
|---|---|---|
| Production-trade stories linked per week | ~41 | **106.2** |
| … of which to a film with no date when the story ran | effectively 0 | **60.6** |
| Link precision, 60 sampled links | 59 about the film | **58** about the film |
| (film, day) pairs carrying exactly one linked story | 67.7% (147 of 217) | **77.6%** (979 of 1,262) |
| Events spanning zero days | 164 of 199 (82.4%) | **909 of 1,050** (86.6%) |
| Split beats, by NEU-970's defect search | ~1 in six weeks | **1 confirmed, 1 probable in 13 weeks** |
| All clustering defects found, split beats and over-merges | 5 (≈5 per six weeks) | **35** (≈16 per six weeks) |
| … per visible story event | 5 of 87 (5.7%) | 35 of 580 (6.0%) |
| `casting` and `announced` as a share of visible story events | 20.7% and 1.1% | **46.6% and 12.1%** |

**The project does what it was built to do.** Trade links more than doubled, between about 63% and
85% of the gap NEU-970 measured has closed, and sampled precision did not move.

**Whether clustering degraded depends on how the third measure is read, and that is the judgement
this ticket leaves to Tom.**

- By NEU-970's own method — the split-beat search — it held, and the first two measures improved.
- That search cannot see the opposite failure. Reading the casting events by hand found
  **over-merges**: a later signing recorded inside the film's earlier casting event. The baseline
  had them too (4 of its 17 casting events) and did not count them.
- Counting both kinds in both windows, the **rate did not move** (5.7% → 6.0% of visible story
  events) and the **count roughly tripled** (≈5 → ≈16 per six weeks), because there are three times
  as many visible story events a week and casting is now nearly half of them.

So quality per event held, and users meet about three times as many defects. Recommendation, mine:
this is not the trigger ADR-0004 was waiting for, and it is worth a ticket of its own. The
reasoning, and what it leaves untested, is under
[Over-merged casting events](#over-merged-casting-events).

> **Decided 2026-12-02, after this note was read:** clustering stays closed. The decision is
> recorded as an amendment to [ADR-0004](../adr/0004-clustering-stays-with-the-llm.md).

Two more things the three measures do not show:

- **The retrieval cap has been saturated on about 56% of stories since the cast tranche**, and all
  91 link runs in the window are soft breaches. See
  [Retrieval health](#retrieval-health-the-72-guard).
- **82% of the undated films admitted 90 or more days ago have had no TMDB change and no linked
  story since**, and at N = 365 none of them leaves the working set before August 2027. See
  [Admitted films](#admitted-films-stories-and-dormancy).

## Method, and the proof it is the same one

"A different method produces a different number and answers nothing", so section A of the query
file reproduces the recorded baseline before anything else is measured. Three definitions carry it:

- A story's day is `published_at::date` (UTC). Linked is `film_id IS NOT NULL`.
- **Production trade** is every trade feed except ScreenRant: Deadline, Variety, The Hollywood
  Reporter, The Wrap, Screen Daily, IndieWire, Filmmaker Magazine.
- The baseline is the corpus **as it stood on 2026-08-05**: stories fetched, links made and events
  created before 2026-08-06. Later runs attached new stories to old events, which is why the old
  numbers do not fall out of a plain date filter.

| Baseline figure | Recorded (ADR-0004) | Reproduced |
|---|---|---|
| Production-trade stories linked per week | ~41 | 247 in the window: **41.2** over six weeks |
| Rescuable stories per week (20% of production-trade `no-match`) | ~71 | 2,181 `no-match`: 20% is **72.7** over six weeks |
| (film, day) pairs with exactly one linked story | 67.7% | 147 of 217, **67.7%** |
| Events spanning zero days | 164 of 199 | **164 of 199** |
| Split-beat candidate pairs, of which `other` | 227, 223 | 233, 227 — and 4 to 6 visible either way |
| `other` events | 112 of 199 | **112 of 199** |

The split-beat pair count is the one that does not land exactly: `occurred_at` has been recomputed
from surviving stories since it was taken. The visible pairs, the ones read by hand, are the same
handful.

Three things about the baseline change how the headline should be read:

- **The window is 40 days, not six weeks.** The recorded rates divide by six, and the first two
  rows above follow that so they can be compared. Over the actual 5.7 weeks they are 43.2 and 76.3.
- **~71 a week is the rescuable increment, not a ceiling.** ADR-0004's sentence is "roughly 71/week
  against the ~41/week currently linked": 71 more stories, for about 112 in all. Spec §7.1 and the
  ticket both call 71 the ceiling.
- **~41 a week averages a series that was rising.** Its five full calendar weeks run 26, 23, 63,
  53, 56.
  Four of the seven feeds (The Wrap, Screen Daily, IndieWire, Filmmaker Magazine) published their
  first stories on 2026-07-14 and supply 13.4 a week from then; the three that were live
  throughout went from 21.4 a week before 07-13 to 44.3 after, for reasons this note did not
  chase. From 07-13 on, with every feed live, the baseline rate was **57.7 a week** (198 stories
  over 3.4 weeks), and the same 20% of `no-match` is 91 a week.

## The headline: production-trade stories linked per week

**106.2 a week** (1,380 stories over 13 weeks, across 660 films), against ~41. Over the last six
weeks alone it is 98.2. The link rate — linked over fetched — went from 9.0% to **15.1%**.

| Admission path of the film linked to | Stories | Per week |
|---|---|---|
| The sweep, undated at admission | 814 | **62.6** |
| In the catalog before the first tranche | 497 | 38.2 |
| Discover since, already dated | 69 | 5.3 |

| State of the film on the day the story ran | Stories | Per week |
|---|---|---|
| Undated, and still undated | 677 | 52.1 |
| Undated then, dated since | 111 | 8.5 |
| Dated | 592 | 45.5 |

So **60.6 stories a week link to a film that had no release date when the story was published**.
Before the expansion that was effectively zero: ADR-0004 counts 2 undated films in 1,251.

Per outlet, over each window's actual length (so the baseline column sums to 43.3, not 41.2):

| Outlet | Baseline per week | Post per week |
|---|---|---|
| Deadline | 12.1 | 36.1 |
| Variety | 14.7 | 27.8 |
| The Hollywood Reporter | 8.4 | 19.2 |
| The Wrap | 4.6 | 12.9 |
| Screen Daily | 1.2 | 7.1 |
| IndieWire | 2.3 | 3.1 |
| Filmmaker Magazine | 0.0 | 0.0 |

**Links to already-dated films did not keep pace.** They are 45.5 a week now. Against the
all-feeds weeks of the baseline that is a fall from 9.8% of stories fetched to 6.5%. It is not
established why: those baseline weeks include Comic-Con, which is trailer season for exactly the
dated films the catalog then held, and that alone could account for it. But it is also what a
saturated candidate cap would look like, so it is noted here and again under retrieval health.

### How much of the gap closed

Between about **63% and 85%**, depending on which estimate of the gap is used. Every one says most
of it.

| Estimate of what was rescuable | Per week | Rescued (60.6) as a share |
|---|---|---|
| As recorded by NEU-970 | 71 | 85% |
| Measured now: rescued, plus production news still missed (class A below) | 60.6 + ~18 | 77% |
| NEU-970's 20%, over the baseline weeks every feed was live | 91 | 67% |
| Measured now, counting any news about an uncatalogued upcoming film (classes A and B) | 60.6 + ~36 | 63% |

The 60.6 counts every beat linked to an undated film, trailers included, so the last row is the
like-for-like one and the first two flatter the result a little.

The "measured now" rows come from repeating NEU-970's sample. It hand-classified 60 production-trade
`no-match` stories and found ~20% were production news about a film with no TMDB date. The same
sample from the post window (60 stories, ordered by `md5(id)`, `…-no-match-sample.csv`):

| Class | Of 60 | Share | Per week, at 544 `no-match` a week |
|---|---|---|---|
| A. Production news about a film not in the catalog (NEU-970's class) | 2 | **3.3%**, was ~20% | ~18 |
| B. Other news about an upcoming film not in the catalog (a trailer, a cast interview) | 2 | 3.3% | ~18 |
| C. About a film that was in the catalog when the story ran | 4 | 6.7% | ~36 |
| D. Not news about an upcoming film | 52 | 86.7% | — |

Two of 60 is a small count. The true share is somewhere under about 11%, and "~18 a week" is an
order of magnitude, not a measurement.

Class C is the more useful line. Those four stories (*Honeymoon / Funeral*, the untitled James
Bond film, *Eternal Return*, *Being Heumann*) are not a discovery gap: the film was there and the
link was not made. At this sample's rate, missed links to films already in the catalog are now as
large as everything discovery still leaves behind.

### Link precision

Spec §7.1 asks for the lift "without a drop in link-stage precision". NEU-970 did not record a
precision figure, so both windows were sampled here, 60 linked production-trade stories each,
ordered by `md5(id)` (`…-linked-sample.csv`):

| | Baseline | Post |
|---|---|---|
| About the film it is linked to | 59 | **58** |
| Tangential — the link should not have been made | 1 | 2 |
| Linked to a different film from the one the story is about | 0 | 0 |

No drop that a sample of 60 can see. The tangential links are a festival line-up attached to one
of the films in it (baseline), and two stories about a person attached to that person's next film
(post): Destin Daniel Cretton's overall deal with Sony, on *Spider-Man 5*, and Michael Mann's
accident at a gun range, on *Heat 2*. 23 of the 60 post links are to an undated film, and both
tangential ones are among them.

## The three clustering numbers

| | Baseline | Post, 13 weeks | Post, last six weeks |
|---|---|---|---|
| (film, day) pairs with exactly one linked story | 67.7% (147 of 217) | **77.6%** (979 of 1,262) | 80.4% (of 556) |
| Story-sourced events spanning zero days | 164 of 199 (82.4%) | **909 of 1,050** (86.6%) | 405 of 450 (90.0%) |
| Split beats | ~1 in six weeks | **1 confirmed, 1 probable** | — |

The first two moved the opposite way from the one NEU-970 worried about. Admitting undated films
brought in films with one story each, not films with many: 770 of the 1,050 events hold a single
story, and of the 1,262 film-days only 34 carry five or more stories.

**The defect search**, as ADR-0004 ran it: pairs of events on the same film, of the same type,
within 14 days of each other. 818 pairs among story-sourced events created in the window: 779 are
`other`, which no surface shows, and **39 are `casting`**. No other visible type produced a pair.
Read by hand (`…-split-beat-pairs.csv`), 37 of the 39 are correct splits of different performers;
23 of them are the *Snoop* biopic, announced one role at a time. The remaining two:

- ***The Bell Jar*, 2026-09-08 — a split beat.** Deadline's and Variety's reports of the same cast
  announcement (Danielle Deadwyler, Ike Barinholtz, Connor Storrie and others) became two casting
  events on the same day.
- ***The Reception*, 2026-11-02 — probably a split beat.** Variety led with Dominic West, John
  Cleese and Portia de Rossi; Deadline with Guy Pearce, Sabrina Impacciatore and two more. One
  ensemble announcement reported with different names up front, or two announcements on one day.
  The headlines do not settle it.

That is 0.5 to 0.9 split beats per six weeks, against ~1.

One more of the same kind, which the search cannot see because it runs across two films: TMDB
carries **two entries for the same untitled Alex Garland film** (ids 1798025 and 1798031), the
sweep admitted both on 2026-10-16, and the Zendaya casting was split across them, four stories on
one and two on the other. One instance in 13 weeks. 133 folded titles are shared by two or more
undated films admitted since the first tranche, though most of those will be different films
that share a name.

### The type mix moved, as predicted

Share of visible story-sourced events (`other` excluded):

| Type | Baseline | Post |
|---|---|---|
| `casting` | 18 (20.7%) | 270 (**46.6%**) |
| `trailer` | 40 (46.0%) | 91 (15.7%) |
| `first_look` | 16 (18.4%) | 75 (12.9%) |
| `announced` | 1 (1.1%) | 70 (**12.1%**) |
| `company_attached` | 0 | 26 (4.5%) |
| `production_start` | 2 (2.3%) | 25 (4.3%) |
| `release_date` | 9 (10.3%) | 13 (2.2%) |
| `production_wrap` | 1 (1.1%) | 8 (1.4%) |
| `company_removed` | 0 | 2 (0.3%) |

`other` fell from 112 of 199 events (56%) to 470 of 1,050 (45%).

And these are the types where several outlets report one beat: 36% of casting events hold more
than one story (97 of 270, 80 of them from more than one outlet) and 31% of `announced` events do
(22 of 70).

### Over-merged casting events

The mechanism NEU-970 named — attach quality starts to matter on casting — is real, but it does not
show up as split beats. It shows up as the more serious failure of the pair: a *later, different*
signing attached to the film's existing casting event, so the beat has no card of its own.

Every multi-story casting event in both windows was read (`…-casting-events.csv`; 4 of the 270
post events are superseded, leaving 266 published):

| Verdict | Baseline (13 multi-story, of 17) | Post (94 multi-story, of 266) |
|---|---|---|
| One beat, or follow-up coverage of it | 9 | 62 |
| **Over-merge: a later casting announcement** | **4** | **27** |
| Over-merge: a different kind of beat (a sale, a director change, a production start) | 0 | 4 |
| Over-merge: a story whose beat has its own event | 0 | 1 |

*Naughty* is the clearest case. One casting event, opened on 2026-09-16 for Chase Sui Wonders,
went on to collect Regina Hall (10-07), Ike Barinholtz (10-08), Samara Weaving (10-21), and Kate
Berlant and John Early (10-22). None of the four later signings has a card, and none of those
performers is in the event's `subject_key`.

How to count it:

| | Baseline | Post |
|---|---|---|
| Over-merged casting events | 4 | 32 |
| … as a share of casting events | 24% (4 of 17) | 12% (32 of 266) |
| … as a share of multi-story casting events | 31% (4 of 13) | 34% (32 of 94) |
| All defects found: these, plus split beats | 5 (4 + 1) | 35 (32 + 2 + the Garland split) |
| … per six weeks | ≈5 | ≈16 |
| … per visible story event | 5.7% (5 of 87) | 6.0% (35 of 580) |

- **It is not new.** 4 of the baseline's 17 casting events did the same (*The Conjuring: First
  Communion*, *The Catch*, *Jason Statham Stole My Bike*, the untitled *Ocean's* prequel).
  NEU-970's search looked for splits and so did not count them, and its "~1 defect" is the *Dune:
  Part Three* split alone.
- **The rate is flat and the count tripled.** Where an over-merge is possible at all — an event
  with more than one story — it happens about a third of the time, then and now. The share of all
  casting events fell only because most new casting events hold one story.
- **What a user sees** is a missing card, not a duplicate. The signing does not appear on the feed
  on its day, and someone following the performer hears of it only if TMDB's own credits catch up
  and a catalog-sourced `casting` card fires.

**The cause is not established.** Two facts bear on it:

- The cluster prompt's casting rule (`link/cluster.py`) pulls both ways. It says "when a new story
  names a performer who already appears in an EXISTING casting event — alone or alongside others —
  attach it there", and then "Open a new casting event only for a genuinely different performer
  or role". A headline of the form "Regina Hall joins Jennifer Aniston in *Naughty*" satisfies
  the first sentence while reporting exactly what the second describes. But that pattern is the
  minority: of the 44 later-day stories in the 27 events, only 12 have a headline naming a
  performer the event already recorded.
- When the model does say attach, the code takes its word. The create branch of
  `apply_cluster_decisions` compares the group's `cast` with the film's recorded names; the
  attach branch does not look at it.

> **Established 2026-12-03, after this note was written (NEU-2741):** the cause is the prompt rule
> in the first bullet above.
> The model reads the summary as well as the headline, and with it the rule's first sentence
> applies to 28 of the 37 calls that attached a later signing. The fix chosen is to rewrite the
> rule (NEU-2743), not a check in the attach branch. See
> [`2026-12-03-neu-2741-casting-over-merge-cause.md`](2026-12-03-neu-2741-casting-over-merge-cause.md).

**Why this is not, on my reading, the signal to re-open the clustering project.** ADR-0004's
trigger is a rising defect *rate*, and the rate is flat. The design it preserves attaches by
similarity within a type, and two headlines about one film's cast are about as similar as
headlines get, so I would expect it to make the same merges; that is an expectation, not a test.
And the defect is confined to one type with one shape, which is a smaller thing to fix than a
replacement of the stage.

What I would open instead is a ticket to find out what the model was shown for those 27 events and
then choose between tightening the prompt rule and a check in the attach branch. A check there is
close kin to the "deterministic attach rules" ADR-0004 already rejected, and a naive one would
re-split the fuller-cast-list reports the prompt rule exists to keep together — the *Bell Jar*
split above is that pattern going wrong the other way. So it needs its own design, not a line in
this note.

## Catalog-sourced against story-sourced events

Visible, published events with `occurred_at` in the window:

| Provenance | Events | Share |
|---|---|---|
| Catalog ("via TMDB") | 4,203 | **88.0%** |
| Story | 573 | 12.0% |

| Type | Catalog | Story |
|---|---|---|
| `casting` | 1,114 | 265 |
| `release_date` | 802 | 13 |
| `crew_attached` | 546 | 0 |
| `production_wrap` | 516 | 8 |
| `company_attached` | 408 | 26 |
| `production_start` | 255 | 24 |
| `company_removed` | 174 | 2 |
| `cast_removed` | 145 | 0 |
| `now_available` | 128 | 0 |
| `canceled` | 50 | 0 |
| `collection_attached` / `_removed` | 37 | 0 |
| `crew_removed` | 17 | 0 |
| `trailer` | 11 | 90 |
| `first_look` | 0 | 75 |
| `announced` | 0 | 70 |

Seven of every eight events a user can see now come from TMDB. This counts events, not feed
cards: it is what the surfaces have to draw on, before any grouping the feed applies, so it
answers "how much of the feed is via TMDB" only approximately. The two sources barely overlap by
type. Trailers, first looks and announcements are still almost entirely the trades'; release
dates, crew and production milestones are almost entirely TMDB's. Casting is the one type both
produce in volume.

## Admitted films: stories and dormancy

| Admission path | Films | Still undated | Ever had a linked story | Any visible event |
|---|---|---|---|---|
| The sweep, undated at admission | 9,324 | 8,492 | 516 (**5.5%**) | 1,623 (17.4%) |
| In the catalog before the first tranche | 1,620 | 39 | 253 (15.6%) | 599 (37.0%) |
| Discover since, already dated | 1,737 | 12 | 47 (2.7%) | 392 (22.6%) |

**5.5% of admitted films ever received a linked story.** The spec predicted this in §1.2 — "most
newly-admitted undated films will have zero stories, forever" — and it is the same order as the
8% that spec records for the dated catalog on 2026-08-10. The bar was not set too low for the
thesis: those 516 films carry 62.6 trade stories a week, more than the films that were in the
catalog before them. And catalog-sourced events are what make the rest worth having: 17.4% of
admitted films have something to show, three times the share that has a story.

**None has gone dormant, and none can before August 2027.** Dormancy is derived, and prod runs the
placeholder N = 365 (`SWEEP_DORMANCY_DAYS` unset), so the earliest possible transition is a year
after the first admission. "What fraction went dormant" is therefore zero by construction. What
the data can say is how quiet the admitted films are. Of the 3,961 sweep-admitted films that are
still undated and were admitted 90 or more days before the snapshot:

| Since admission | Films | Share |
|---|---|---|
| No TMDB change and no linked story | 3,247 | **82.0%** |
| At least one TMDB change | 629 | 15.9% |
| At least one linked story | 182 | 4.6% |

At N = 90 about four in five of them would already be out of the retrieval index. Choosing N is
NEU-1118's question, not this note's. The retrospective answer the ticket asked for is this: the
admission bar admits mostly films nothing will ever be said about, by design, and dormancy — the
rule meant to make that affordable — is not yet doing anything.

## Retrieval health (the §7.2 guard)

Not one of the ticket's numbers, but it is the guard the spec names beside them, and it is not
green. Week by week, starting two weeks before the window to show the ramp:

| Week of | Link runs | Stories | Cap saturation | Mean candidates | Soft breaches |
|---|---|---|---|---|---|
| 2026-08-03 | 2 | 184 | 1.1% | 9.2 | 0 |
| 2026-08-10 | 9 | 1,637 | 13.1% | 19.3 | 3 |
| 2026-08-17 | 7 | 1,615 | 48.9% | 38.5 | 7 |
| 2026-08-24 | 7 | 1,616 | 52.7% | 39.4 | 7 |
| 2026-08-31 | 7 | 1,816 | 57.0% | 40.3 | 7 |
| 2026-09-07 | 7 | 1,971 | 57.6% | 40.3 | 7 |
| 2026-09-14 | 7 | 1,834 | 56.7% | 40.5 | 7 |
| 2026-09-21 | 7 | 1,741 | 55.1% | 40.0 | 7 |
| 2026-09-28 | 7 | 1,641 | 55.3% | 40.2 | 7 |
| 2026-10-05 | 7 | 1,852 | 53.9% | 39.8 | 7 |
| 2026-10-12 | 7 | 1,747 | 55.9% | 40.0 | 7 |
| 2026-10-19 | 7 | 1,969 | 57.5% | 40.4 | 7 |
| 2026-10-26 | 7 | 1,737 | 58.0% | 40.8 | 7 |
| 2026-11-02 | 7 | 1,713 | 59.4% | 41.0 | 7 |
| 2026-11-09 | 5 | 1,395 | 59.4% | 41.1 | 5 |

Within the window itself (from 2026-08-15): 91 link runs, 23,110 stories, **55.6% saturated**
against a 5% warn rate, all 91 runs a soft breach, zero-candidate rate 0.00%. The code default for
K is still 47, the value NEU-1135 chose on the post-writers catalog (2,695 active films), where it
saturated 1.89% of stories. The cast tranche opened the next day, and the 5% warn rate was
calibrated before it too.

What this note cannot say is whether saturation is costing links. A saturated story is one where
the cap discarded a film that cleared the threshold; whether it discarded the *right* film needs
the tuning grid NEU-1135 ran, and `ingest.link_retrieval_probe` is empty. Two things here are
consistent with a cost and prove nothing: the four class-C stories in the residual sample, and the
fall in links to already-dated films from 9.8% to 6.5% of stories fetched. The two levers are a
fourth T/K pass and NEU-1118's N, and the dormancy figures above suggest N is the larger one.

## What this note does not cover

- **The snapshot is 19 days old.** The window ends 2026-11-13, not today. Re-run the query file
  on a fresh copy by moving `:post_end`; the samples are ordered by `md5(id)`, so the same stories
  come back and only new ones need reading.
- **The cluster-decision log lines NEU-970 added were not read.** ADR-0004 names them as the
  baseline for a re-opened project. They are in the worker's container logs on prod, not in the
  database, and there are none from before the expansion to compare with. Every figure here is
  from tables.
- **Over-merges outside casting were not counted, in either window.** The 23 other visible events
  spanning more than three days were read alongside the casting ones — two trailers for one film
  in a single `trailer` event, for *Slayground*, *Whalefall* and *Wildwood*, are the same failure —
  but they were not classified, so the defect counts above are a floor.
- **Hand classification was done from headlines**, not the stories' full text, by one reader.
- **Three figures are quoted, not measured here:** 8% of the dated catalog with a story on
  2026-08-10 (spec §1.2), 2 undated films in 1,251 (ADR-0004), and the *Dune: Part Three* split
  as the baseline's one split beat (ADR-0004).
