# The catalog-event backlog window — 2026-12-03

> NEU-1123, the re-measurement of `SWEEP_EVENT_LOOKBACK_DAYS` the ticket deferred until NEU-1121
> had landed and all three tranches were open
> (`docs/specs/backlotter-undated-film-discovery-project-spec.md` §5,
> `docs/adr/0014-catalog-sourced-events.md`, `docs/adr/0016-the-feed-groups-by-publication-date.md`).
> Taken against the same prod-refreshed local database as the NEU-1091 and NEU-1118 notes, whose
> last run is **2026-11-13 23:00 UTC**: 12,681 films, and 95 feed days of catalog-sourced events
> from 2026-08-11 to 2026-11-13, 4,365 of them. An event is counted as catalog-sourced by where
> it was born (`provenance = 'catalog'`), whether or not a story attached later.
> Every figure here is printed by `2026-12-03-neu-1123-queries.sql`; the query is named beside
> each.

## Outcome

| Question | Was | Now | Basis |
|---|---|---|---|
| `SWEEP_EVENT_LOOKBACK_DAYS` | 7, set before any catalog-sourced event existed | **7** (held) | 5 is the lowest the boot accepts. It would have kept 3 events off the 2026-08-11 pass, and leaves a held change two passes to card on where 7 leaves four. Nothing in the record asks for more than 7 |
| A daily ceiling on catalog-sourced events in the feed | none | **none, and not decided here** | The window does not set a day's volume. The section is sized below for whoever decides its length |

**The window stays at 7, and the ticket's reason for doubting it did not hold up.** The
recommendation is mine; the reasoning is below.

- **A tranche flip cards nothing.** The ticket expected each flip to re-run the day-one backlog
  against a bigger catalog, with the cast tranche the largest yet. 4,825 films were admitted on
  2026-08-15 and 2026-08-16, the two days after the cast tranche opened, and not one
  catalog-sourced event was carded on any of them on the day it was admitted. A film's first
  observation is a baseline (spec §5.3), so an admitted film has no change history for the
  window to read.
- **A backlog day needs a carder reading history that is older than the carder.** Three carders
  have opened that way, on two days, all reading `film_field_change`: status on 2026-08-11 (21
  events, 16 of them backlog), and cancellations (4 events) and franchises (3) on 2026-09-24.
  The credit, release-date and studio carders shipped with their history tables and opened on an
  ordinary day's worth.
- **The window has a second job the ticket predates.** Since late September every credit, studio
  and franchise change waits about four days before it cards: attachments in the 72-hour
  quarantine (NEU-1368), credit removals behind the 3-day forward-dwell gate (NEU-1205). Neither
  has a queue table, so the window is the queue. The boot refuses a window under 5 days while
  the quarantine is 72 hours (NEU-1401), so the only shorter values on offer are 5 and 6.
- **Shortening it buys almost nothing.** At 5 days the 2026-08-11 pass would have carded 18
  status events where it carded 21. In the seven weeks since the hold has applied to everything,
  a 5-day window would also have lost 10 settled events of 2,534, nine of them studio or
  franchise removals, and a held change would get two passes to card on where it gets four
  today.
- **Lengthening it has no evidence behind it.** Each extra day adds about 51 events to the
  tallest day a catch-up can make, and the record does not show a change the 7-day window is
  known to have lost.
- **The tall days are the steady state, not a backlog.** Since the studio carder's first cards,
  the Not yet reported section holds 48 rows on a median feed day against 6 In the news. That is
  one day of changes on a catalog of 12,681 films, and no window changes it.

## What has changed since the ticket was written

- **NEU-1121 landed.** The first sweep carded 77 events, 56 of them release-date events read off
  TMDB's primary date. Those were re-assessed and removed; 21 status events are what the day
  holds now.
- **Six phases read the window, not one.** Status, credit attachments, credit removals, release
  dates, studios and franchises each take `lookback_days` (`pipeline_run.py`). Availability and
  trailer events are catalog-sourced too, but their phases do not read it.
- **The quarantine made the window a queue** (NEU-1368, ADR-0017 D-3), and the boot check ties
  the two settings together (NEU-1401): the hold must fit inside the window with 48 hours to
  spare.
- **The feed is sectioned and the second section is shown in full.** NEU-1136 split each feed
  day into In the news and Not yet reported, NEU-1138 removed the within-day cap, and NEU-1467
  renders Not yet reported expanded, laid out by update type.

## Does a tranche flip re-run day one?

No. Query B1 takes the films admitted on each day of the two weeks the tranches opened and
counts the catalog-sourced events carded on them:

| Day | Films admitted | Events on them that day | … by the next day | … within a week | All catalog-sourced events that day |
|---|---|---|---|---|---|
| 2026-08-11 | 701 | 0 | 3 | 14 | 21 |
| 2026-08-12 | 454 | 0 | 3 | 19 | 8 |
| 2026-08-13 | 275 | 0 | 1 | 4 | 10 |
| 2026-08-14 | 144 | 0 | 0 | 2 | 20 |
| 2026-08-15 | 2,867 | 0 | 8 | 62 | 28 |
| 2026-08-16 | 1,958 | 0 | 6 | 33 | 31 |
| 2026-08-17 | 624 | 0 | 0 | 15 | 32 |

2026-08-15 is the first sweep with all three tranches open: its run summary is the first with no
`no_tranche` skips, and it admitted 2,856 of that day's 2,867 films, the rest coming in outside
the sweep (query B4). The catalog went from 1,620 films to 8,643 in that week (B3), and the
tallest of those feed days carried 32 catalog-sourced events.

The ticket's sentence "every admitted film brings its own change history into the window" is
the part that was wrong. Admission is an insert, the `film_field_change` trigger fires on
updates only, and the credit, release-date and studio histories each record a film's first
observation as a baseline (spec §5.3). The 2026-08-11 pile-up came from the 1,620 films already
in the catalog, whose status history went back 37 days.

What a bigger catalog does change is the ordinary day. Query B2: 261 to 309 catalog-sourced
events a week in the four weeks after the tranches, and 350 to 432 in each full week since the
studio carder's first cards on 2026-09-28, on a catalog growing by about 300 films a week.

## The first pass

Query D1 rebuilds 2026-08-11 from `film_field_change`, which held 37 days of history that
morning, and counts the status events a first pass would have carded at each window:

| Window (days) | Status events | … written by the pass itself |
|---|---|---|
| 1 | 6 | 5 |
| 3 | 11 | 5 |
| 5 | 18 | 5 |
| **7** | **21** | **5** |
| 14 | 30 | 5 |
| 21 | 42 | 5 |
| 37 (all of it) | 51 | 5 |

The 7-day row is the 21 events the day recorded, which is the check that the reconstruction
counts what the sweep carded. Five of them were changes the pass's own refresh wrote, which no
window removes, so the guard let through 16 events of backlog where no floor would have let
through 46. The 56 release-date events the same pass carded are not rebuilt here: the
primary-date history that produced them raises no events since NEU-1121.

Query A3 is every event type's first day against an ordinary day for the same type:

| Event type | First carded | Carded that day | Median day after | Reads the window |
|---|---|---|---|---|
| `production_start` | 2026-08-11 | 9 | 3 | yes |
| `production_wrap` | 2026-08-11 | 12 | 5 | yes |
| `casting` | 2026-08-12 | 5 | 13 | yes |
| `crew_attached` | 2026-08-12 | 1 | 6 | yes |
| `release_date` | 2026-08-13 | 2 | 9 | yes |
| `cast_removed` | 2026-08-28 | 22 | 2 | yes |
| `crew_removed` | 2026-08-28 | 1 | 1 | yes |
| `canceled` | 2026-09-24 | 4 | 1 | yes |
| `collection_attached` | 2026-09-24 | 3 | 1 | yes |
| `now_available` | 2026-09-24 | 44 | 2 | no |
| `trailer` | 2026-09-25 | 2 | 1 | no |
| `company_attached` | 2026-09-28 | 8 | 7.5 | yes |
| `company_removed` | 2026-09-28 | 1 | 3 | yes |
| `collection_removed` | 2026-09-30 | 1 | 1 | yes |

Six rows stand above their ordinary day, for three different reasons.

- **`production_start`, `production_wrap`, `canceled` and `collection_attached` are the window's
  backlog.** Each carder shipped onto `film_field_change` rows that already existed; the table
  went back 37 days on the morning of the first sweep. The two cancellations and two franchise
  events that needed six or seven days on 2026-09-24 are that backlog (query C3).
- **`cast_removed` is a one-off backfill of removals** (NEU-1200) that does not read the window:
  11 of its 22 events card changes more than seven days old (query A4).
- **`now_available` is the largest first day after 2026-08-11, and the window does not guard
  it.** The availability phase carded 44 films on its first day against a median of 2. Whatever
  bounds that phase's first pass is its own, and this setting is not it.

The rest opened on an ordinary day, because the history table and its carder shipped together.

So the window is a day-one guard for one table. `film_field_change` records every tracked field
of `catalog.film`, and a future carder for a field it already records would open on up to seven
days of it. Query D3 gives the size per field: `title`, for one, has 872 changes over the
table's 132 days, about 46 in a 7-day window.

## How much of the window a pass uses

Query C1b counts the events carded since 2026-09-24, the first feed day on which every credit
attachment came out of the quarantine, by the smallest window that would still have reached
them:

| Family | Events | 1 day | 3 | 4 | 5 | 6 | 7 |
|---|---|---|---|---|---|---|---|
| Release date | 448 | 448 | | | | | |
| Status | 464 | 460 | 1 | 1 | | | 2 |
| Credit attached | 906 | | | 904 | 1 | | 1 |
| Credit removed | 91 | | | 91 | | | |
| Studio | 588 | | | 575 | 5 | 5 | 3 |
| Franchise | 37 | | | 33 | 1 | 1 | 2 |
| **All** | **2,534** | **908** | **1** | **1,604** | **7** | **6** | **8** |

- **Status and release dates card on the pass that records them or the next one**, and use one
  day of the window.
- **Everything held cards on the fourth daily pass.** A change recorded during a sweep waits 72
  hours and is first eligible at the pass after that, about 94 hours on. NEU-1372 measured the
  same figure.
- **21 events needed more than four days** (query C3). Four are the 2026-09-24 backlog above. Of
  the other 17, 15 are studio or franchise removals: a removal cards only once the company or
  collection is still gone after the hold, and a few settle late. Five of the 17 were carded on
  the last pass that could reach them.

Query C2b replays those seven weeks against each window:

| Window (days) | Carded | Lost | … of which first-pass backlog |
|---|---|---|---|
| 3 | 909 | 1,625 (64.1%) | 4 |
| 4 | 2,513 | 21 (0.8%) | 4 |
| 5 | 2,520 | 14 (0.6%) | 4 |
| 6 | 2,526 | 8 (0.3%) | 3 |
| **7** | **2,534** | **0** | **0** |

The last column is from query C3. Dropping first-pass backlog is what a shorter window is for,
so the cost of 5 days is the other 10: nine studio or franchise removals and one casting. Over
the whole record, hold or no hold, the same replay loses 25 of 4,212 at 5 days (query C2), and
that count includes the 3 status events a 5-day window would have kept off 2026-08-11.

A 4-day window would have carded 99% of these events, and the boot refuses it: the hold is
observed at a pass, so a 72-hour quarantine can run to 120 hours, and
`validate_sweep_configuration` requires the window to cover that. Five days is the floor while
the quarantine is 72 hours, and 7 days admits a quarantine of up to 120.

**The window is also how many passes a change gets.** A held change is eligible from the fourth
daily pass after it and still inside a 7-day window on the seventh: four passes, so carding can
fail three days running before one is lost. At 6 days it is three passes, at 5 it is two. Status
and release-date changes get seven or eight. The same arithmetic prices a longer quarantine at
today's window: 96 hours leaves three passes and 120 leaves two.

## W days of changes in one pass

A window of W days caps the tallest day a catch-up can make at W days of changes. Query D2 sums
windowed events by the day of their change, over every W-day span since the hold went live:

| W (days) | Median span | Largest span |
|---|---|---|
| 1 | 51 | 95 |
| 3 | 160 | 247 |
| 5 | 263 | 319 |
| **7** | **362** | **407** |
| 10 | 515 | 593 |
| 14 | 719 | 812 |

That day has not happened. Query E: 97 sweep runs in 95 days, one failed and one cancelled, both
on 2026-08-11, which also has a successful run. No day is without a successful sweep, and the
longest gap between two successful starts is 26 hours 40 minutes. The window's slack has never
been drawn on, in either direction.

Two things keep the catch-up day smaller than the table suggests. A sweep that does not run
records no changes for the films only it refreshes, so an outage does not queue seven days of
aged rows for them: the first refresh afterwards records one change per field, stamped that
morning. And a new carder reads one type's history, not all six families'.

## The feed

Query A1, catalog-sourced events carded per feed day:

| Month | Days | Events | Median day | 90th percentile | Tallest day |
|---|---|---|---|---|---|
| 2026-08 (from the 11th) | 21 | 699 | 32 | 49 | 67 |
| 2026-09 | 30 | 1,337 | 40 | 60.5 | 100 |
| 2026-10 | 31 | 1,667 | 52 | 64 | 90 |
| 2026-11 (to the 13th) | 13 | 662 | 51 | 59.4 | 71 |

Query F1 counts rows per feed day in each section as the page lays them out. An In the news row
is a film. A Not yet reported row is a film under an update type, so a film with a casting and a
studio change that day is two rows.

| Month | In the news, median | In the news, tallest | Not yet reported, median | 90th percentile | Tallest | Days it is the taller section |
|---|---|---|---|---|---|---|
| 2026-08 | 5 | 17 | 32 | 43 | 64 | 20 of 21 |
| 2026-09 | 6 | 15 | 40 | 60.3 | 84 | 30 of 30 |
| 2026-10 | 5 | 12 | 49 | 59 | 71 | 31 of 31 |
| 2026-11 | 11 | 19 | 48 | 57 | 66 | 13 of 13 |

The section grew a step when the studio carder's first cards arrived on 2026-09-28 (query F2):
a median of 37.5 rows a day before, 48 since, with a 90th percentile of 64 and a tallest day of
84 rows on 2026-09-30 (F3). Since then a day's rows are, on average, 13.4 Cast, 10.4 Studios, 9.0
Production status, 8.5 Release date, 6.6 Crew, 1.7 Now available and 0.7 Franchise (F4).

No day in the record looks like the one the ticket was filed over. 2026-08-11 was 77 events
against a baseline of 1 to 5. The tallest section in the record, 84 rows, is 1.9 times the
median day's 44.

**On the ticket's second question.** The ticket asked whether catalog-sourced cards need a daily
ceiling so they do not crowd out story-sourced ones, and said to look at the sectioned feed
before designing one.

- **Within a day, sectioning answered it.** In the news leads however tall the other section is,
  which is what the ticket's 2026-08-13 note expected.
- **What is left is the length of the page.** A reader scrolls past about 48 Not yet reported
  rows to reach the previous day's news, every day. NEU-1467 chose to show the section expanded,
  but its spec does not discuss length, and the section has grown since the studio carder
  shipped. So this is sized here and not settled.
- **The window is not the lever.** It decides which pass cards a change, not how many changes a
  day brings. A cap on carding would suppress real changes, which the ticket itself warns
  against.

My recommendation is no ceiling, and that length, if it is judged a problem, is a presentation
change to the section on its own ticket. That judgement needs someone to read the rendered
page, which this note did not do.

## What would change this

- **A longer quarantine.** NEU-1372 found a heavy tail of reverts past 96 hours. At a 7-day
  window a 96-hour quarantine leaves a held change three passes and a 120-hour one, the most the
  boot admits, leaves two. Raising the quarantine is the case for raising the window with it.
- **A carder for a field `film_field_change` already records.** Its first pass reads seven days
  of existing history. That is the one way the 2026-08-11 day recurs, and query D3 gives the
  size in advance.
- **A sweep outage of more than three days.** Held changes recorded before it start to age out on
  the fourth missed pass. Nothing reports that today except the `expired` count on sanity holds.
- **A decision to shorten or collapse the Not yet reported section.** That would be a feed change
  with its own ticket, sized from the F tables, and not a change to this setting.

## What this note does not cover

- **The snapshot is 20 days old**, the same one NEU-1091 and NEU-1118 used. Its last run is
  2026-11-13.
- **Changes that aged out of the window without carding.** An event shows a change that was
  carded. A studio removal that settled on day eight has no event and no log row, so the note can
  say five settled changes were carded on their last pass and cannot say how many missed it. Six
  sanity holds did expire (query C4), all for a credit on someone TMDB records as dead, which is
  what that hold is for.
- **Why 17 settled events needed more than four days.** They were not read row by row.
- **The window an event needed is a lower bound for a grouped card.** A credit, studio or
  franchise card that groups several changes is dated by the latest of them, so an older change
  in the same card needed a longer window than the card shows. It is counted from the pass's
  start, taken as the latest sweep run started before the event was created, and in whole days.
- **What bounded the availability phase's first day**, 44 films on 2026-09-24. That phase does
  not read this setting.
- **The sweep's weekly walk** (NEU-2704) postdates the snapshot. It changes how often a seed
  person is asked, not how often a film is refreshed, so it should not move these figures, and
  that was not checked.
- **The rendered feed.** The row counts follow the API's events and the glossary's layout rule.
  Nobody looked at the page, and what its length costs a reader is not measured.
