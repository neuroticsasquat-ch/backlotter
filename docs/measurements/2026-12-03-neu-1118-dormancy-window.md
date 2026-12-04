# The dormancy window and the dormant refresh cadence — 2026-12-03

> NEU-1118, the tuning pass spec §4.4 and ADR-0015 left open for `SWEEP_DORMANCY_DAYS` (N) and
> `SWEEP_DORMANT_REFRESH_DAYS`
> (`docs/specs/backlotter-undated-film-discovery-project-spec.md` §3.3, §4.4, §4.5).
> Taken against the same prod-refreshed local database as the NEU-1091 note, whose last run is
> **2026-11-13 23:00 UTC**: 12,681 films, 9,762 in play, 8,451 of those undated.
> Nothing has ever been dormant in production, so every figure here is a reconstruction: the
> predicate is derived, and the snapshot holds every signal it reads.
> The working-set sizes and the link replay are printed by `probe_dormancy.py`, which runs the
> production index builder and seed query at each N. The quiet-stretch figures are printed by
> `2026-12-03-neu-1118-queries.sql`.

## Outcome

| Constant | Was | Now | Basis |
|---|---|---|---|
| `SWEEP_DORMANCY_DAYS` (N) | 365, a placeholder | **365** (held) | Every N the data can test costs links. N = 60 loses 60 of 514 (11.7%) |
| `SWEEP_DORMANT_REFRESH_DAYS` | 30, a placeholder | **30** (held) | Nothing is dormant at N = 365. Seven in ten comebacks arrive with no TMDB change first, so no cadence would catch them |

**N stays at 365, and this time it is a decision.** The recommendation is mine; the reasoning is
below, and so is what the shorter windows would buy, because that half is real too.

- **A dormant film cannot be linked.** The classifier is only offered films from the retrieval
  index, so a story about a film outside it is rejected, and rejected stories are not retried.
  ADR-0015 says a linked story revives a film. That is true of the predicate and unreachable in
  practice: the only way back is a TMDB change, found by the reduced-cadence refresh. The ticket
  expected a short N to make quiet films "churn in and out of the retrieval index". Some do,
  through TMDB changes. A story cannot bring one back, and until a change does, every story about
  the film is lost.
- **Quiet films keep getting stories, at a rate that has stopped falling by 45 days.** About 0.8%
  to 1% of films quiet for 45 or 60 days get a story in the next 30. The data ends at 94 days,
  and nothing inside it marks a point past which a quiet film is safe to drop.
- **The stories lost are the ones the project exists for.** At N = 60 the replay loses the *Naruto*
  studio deal, *Smile 3* naming its director, Maya Hawke joining *Magic: The Gathering*, Keanu
  Reeves taking over *Maelstrom* and the animated *John Wick* prequel being confirmed.
- **What a short N buys is large and mostly not money.** At N = 60, cap saturation falls from
  55.7% to 4.2%, the mean candidates offered per story from 40.3 to 21.7, and seed people from
  29,859 to 13,851. What saturation costs in links today is not known, so the two sides of this
  trade are not measured in the same unit.

Two things the ticket assumed have changed since it was written:

- **There are two dormancy-governed cost curves now, not three.** The per-film query list was
  deleted with Google News ingestion (NEU-2681, ADR-0032). `_film_titles` no longer exists.
- **The seed set stopped growing by itself.** It went from 23,685 to about 30,000 in the ten weeks
  after the cast tranche and has been flat since late October (30,392 on 11-02, 29,864 on 11-13),
  with nothing dormant. Why was not measured. And since 2026-12-01 a person is asked once a week,
  not daily (NEU-2704), so a seed person costs a seventh of the request it did when the ticket
  was written.

## The horizon

The snapshot can test N up to about 90 days and no further. 5,669 of the 8,451 undated films in
play were admitted in the week of 2026-08-10, when the three tranches opened, and another 909 the
week after. On the snapshot the largest cohort is 94 days old, so no film can be seen quiet for
longer than that:

| N (days) | Dormant on 2026-11-14 |
|---|---|
| 30 | 7,251 |
| 45 | 6,779 |
| 60 | 6,327 |
| 75 | 5,851 |
| 90 | 3,258 |
| 120, 180, 365 | 0 |

The step between 75 and 90 is the August cohort crossing the line, not a property of the films.
For the same reason the 75- and 90-day rows of the replay below understate what those windows
cost: at N = 90 only the last four days of the window have anything dormant in them.

## What each N does to the working set

`probe_dormancy.py`, on 2026-11-14, through `build_candidate_index` and `load_seed_person_ids`.
The last column is not printed by the probe: it is derived from the probe's dormant and
tombstoned counts and the last sweep run (query A5), as the fourth bullet below sets out.

| N (days) | Films indexed | Searchable titles | Index build | Seed people | Refresh requests a day |
|---|---|---|---|---|---|
| 30 | 2,511 | 4,096 | 0.5 s | 10,782 | 2,592 |
| 45 | 2,983 | 4,783 | 0.6 s | 12,365 | 3,038 |
| 60 | 3,435 | 5,393 | 0.5 s | 13,851 | 3,461 |
| 75 | 3,911 | 6,036 | 0.6 s | 15,238 | 3,908 |
| 90 | 6,504 | 9,534 | 1.1 s | 22,881 | 6,377 |
| **365** | **9,762** | **13,764** | **1.5 s** | **29,859** | **9,451** |

- **Retrieval index.** Rows fall by two thirds at N = 60. The build time is not the cost: it is
  under two seconds once per link run at any N, measured in the dev container, not on prod, and
  it moves by a few tenths of a second from one run of the probe to the next. The cost is what
  the cap does to a pool this size, which is in the replay below.
- **Per-film query list.** No consumer. It would equal the films-indexed column if per-film
  fetching ever came back.
- **Seed people.** At N = 60 the set is 46% of what it is today. The sweep reported 29,864 seeds on
  2026-11-13 against this probe's 29,859 for the next day, which is the check that the probe
  measures what the sweep applies. That run took 3h01m. The weekly walk has since cut the
  enumerate half to a seventh of the set a day, and this snapshot predates it, so the runtime a
  smaller seed set would save today was not measured.
- **Refresh requests**, the fourth curve, which the ticket does not name. The sweep selected
  9,451 films to refresh on 2026-11-13, one request each, every day. A dormant film is read once
  every `SWEEP_DORMANT_REFRESH_DAYS` instead, so the column is 9,451 less twenty-nine thirtieths
  of the dormant films. Dormant films already tombstoned as missing from TMDB (131 of the 6,327
  at N = 60) are left out of that, because they are off the daily refresh already. After the
  weekly walk the sweep asks for about 4,300 people a day and these 9,451 films, so this is now
  the larger half.

## What each N does to linking

The replay scores every story the link stage gave a verdict in the last 28 days of the snapshot,
7,039 of them, against the full index at the production T = 0.5 and K = 47. For each N it then
drops a candidate that was undated and had gone N days without a signal **when that story was
judged**, counted as `dormant_film_clause` counts, back from midnight of that day.
`build_candidate_index(as_of=...)` cannot answer this, because its signal subqueries are
unbounded and the story's own link would count as the signal that kept its film active.

| N (days) | Links kept | Links lost | Films losing a link | Cap saturation | Mean candidates offered | Zero-candidate |
|---|---|---|---|---|---|---|
| 30 | 439 | 75 (14.6%) | 58 | 0.7% | 15.8 | 16 (0.2%) |
| 45 | 449 | 65 (12.6%) | 50 | 2.1% | 18.9 | 12 (0.2%) |
| 60 | 454 | 60 (11.7%) | 45 | 4.2% | 21.7 | 9 (0.1%) |
| 75 | 477 | 37 (7.2%) | 29 | 28.5% | 31.9 | 0 |
| 90 | 513 | 1 (0.2%) | 1 | 54.8% | 40.1 | 0 |
| **365** | **514** | **0** | **0** | **55.7%** | **40.3** | **0** |

The N = 365 row is the control. The link runs recorded 58.5% saturation over the same four weeks
(4,260 of 7,282 stories, `ingest.run_retrieval_health`); the replay's 55.7% is a little lower
because it scores every story against one index, the snapshot's, and not the one each run built.
26 linked stories are left out of every row because their film has since been released or called
off, which no N reaches.

**Saturation is where a short N pays.** At N = 60 it is 4.2%, under the 5% warn rate that every
link run in NEU-1091's window breached, and the classifier reads about half as many candidates
per story. NEU-1091 said N looked like the larger of the two levers on saturation, and it is.

**The links are what it costs.** 60 of 514 is 11.7% of all links and about 19% of the 319 links
to undated films, which are the ones the expansion was built to make. They go to 45 films. Section
C of the query file counts the same links in SQL and prints 61: these 60, and one to a film that
has since been released, which the replay leaves out. A sample, from C3:

| Film | TMDB status | Days quiet | Story |
|---|---|---|---|
| Naruto | Planned | 75 | Lionsgate Teaming With Sony To Make Destin Daniel Cretton's 'Naruto' (Deadline; also THR, The Wrap, ScreenRant) |
| Smile 3 | Rumored | 61 | 'Smile 3' Sets David Bruckner to Direct (Variety; also Deadline, THR, The Wrap, ScreenRant) |
| Magic: The Gathering | Planned | 86 | Maya Hawke to Star in 'Magic: The Gathering' Movie (Variety; four other feeds) |
| Maelstrom | Planned | 66 | Keanu Reeves Takes Over Lead In Netflix Actioner 'Maelstrom' From Alan Ritchson (Deadline; three other feeds) |
| Untitled Animated John Wick Prequel | Planned | 83 | Lionsgate Animated John Wick Film With Keanu Reeves Officially A Go (Deadline; three other feeds) |
| Untitled Taika Waititi Star Wars Film | Rumored | 70 | Taika Waititi Confirms His 'Star Wars' Movie Has Been Put 'on Ice' Indefinitely (Variety) |
| Hyena | Planned | 83 | 'Hyena,' Thriller Exec Produced by David Lynch, to Star Kiernan Shipka (Variety; two other feeds) |
| Goblin | Planned | 76 | Chase Sui Wonders In Talks to Join A24's 'Goblin' (Deadline, THR) |
| Cupid | In Production | 87 | Daisy Ridley, Darren Criss, Travis Fimmel & Judy Greer Join Catherine Zeta-Jones (Deadline) |
| The Lüneburg Variant | In Production | 68 | Sebastian Koch, Toni Servillo Set for Gabriele Salvatores' Chess-World Noir (Variety) |

Most of these are the first story the catalog has ever linked to the film: it was admitted in
August on a credit, nothing was written about it for two or three months, and then it was cast,
financed or greenlit. That is the project's thesis working. Two of the 61 rows are noise (a talent
agency signing linked to *The Last Mrs. Parrish*, a short film linked to an untitled feature),
which is the precision NEU-1091 sampled.

**Ten of the 61 are American Film Market headlines.** The market opened in the week of 2026-11-02,
which linked 124 stories to undated films against 51 to 85 in the eight weeks before it (query
B4). The window is therefore a busy one. Without those ten the loss at N = 60 is still about 50
links in 28 days.

**The replay is a floor.** It holds everything else fixed. A link dormancy lost would not have been
there to keep the film active for the next story, and 6 more links in the window followed one that
would have been lost.

### How often a quiet film comes back

Section B1 of the query file takes every quiet stretch on an undated film that reached d days with
30 more days observable, and counts how many ended in those 30 days:

| Quiet for | Stretches | Ended within 30 days | … by a linked story | … by a TMDB change |
|---|---|---|---|---|
| 0 days | 10,140 | 15.3% | 4.48% | 10.8% |
| 14 days | 8,379 | 8.3% | 1.40% | 6.9% |
| 30 days | 7,305 | 6.5% | 0.93% | 5.6% |
| 45 days | 6,437 | 5.5% | 0.75% | 4.8% |
| 60 days | 3,460 | 5.6% | 0.98% | 4.6% |

Recent activity predicts more activity for about a month. After that the rate stops falling: a
film quiet for 60 days is about as likely to wake as one quiet for 45.

**The 60-day row needs a caveat.** Every stretch that long belongs to the August cohort, watched
from October to mid-November, and that is the only stretch of the snapshot with the film market
in it. 7 of its 34 story endings carry a market headline, and none of the 30- or 45-day rows'
do. Without them the 60-day story rate is 0.78% (query B3), level with the 45-day row's 0.75%
and not above it. So the careful reading is that the story rate is flat from 45 days on, at
about 0.8% a month, and that one cohort over one window cannot show more than that.

Flat is enough for the conclusion. Past roughly 45 days N is not separating films that will be
written about from films that will not. It only sets how many films with the same small chance
of a story are outside the index when it comes. About 6,300 dormant films at 0.78% to 0.98% a
month is 49 to 62 films a month getting a story they cannot be linked to, and the replay lost
links to 45 films in 28 days.

Whether that rate falls at six months or a year is the thing spec §4.3 meant by "ground truth",
and this snapshot cannot say.

### Churn

The other way out of a quiet stretch is a TMDB change, at 4.6% of films a month after 60 quiet
days. In the last 28 days of the snapshot 381 films had a stretch of more than 60 days ended by
one (query B2). At N = 60 each of those would be a dormant film returning to the index, once the
reduced-cadence refresh noticed, and staying for at least another 60 days. That is the churn the
ticket expected: about 6% of the dormant pool a month, against about 1% that get a story.

Not all of it means the project moved. The fields those changes touch are in query D2: `status`
and `release_date` lead, and a first release date takes a film out of dormancy's reach for good,
but `poster_path`, `overview` and the two title fields follow. A poster upload revives a film as
surely as a status change does.

## The dormant refresh cadence

A dormant film's only way back is a TMDB change, and the cadence sets how late the sweep notices
one. The question is how often a change comes first. Of the 319 links in the window to a film
that was undated at the time, against a 60-day window (query C1):

| How the link stood | Links |
|---|---|
| No signal of any kind in the 60 days before: lost at any cadence | 61 |
| Only signal was a TMDB change the sweep recorded that morning | 18 |
| Followed a TMDB change that ended the quiet stretch, days earlier | 8 |
| Followed a story that ended the quiet stretch (itself lost, so these go too) | 6 |

So a TMDB change preceded 26 of the 93 comebacks, and for 18 of those it was recorded by the 05:00
sweep four hours before the 09:00 link run: TMDB's editors and the trades react to the same
announcement on the same day. A dormant film is not read that morning unless it is due, which
it is on one morning in 30 or one in 7. At a 30-day cadence nearly all 18 are lost; at 7 days
about six in seven still are. The 8 that followed an earlier change did so by 4 to 20 days, five
of them by 8 to 10, so a 7-day cadence would keep most of those and a 30-day one few.

**The cadence is the small lever.** Going from 30 days to 7 would recover something like 7 links
in 28 days at N = 60, for about 680 more requests a day, against 61 that no cadence recovers. It
stays at 30. If N is ever shortened the cadence should be measured again with it, and 7 is where
this replay points.

Until then the cadence has one job in production: it paces the re-check of the 226 films
tombstoned as missing from TMDB (NEU-1124), about 8 requests a day.

## What would change this

- **The August cohort ages for free.** Both files re-run on a later snapshot by moving `--as-of`
  and `:as_of`. By February 2027 the cohort is 180 days old and the table above gains rows for 90
  to 150 days, which is where a falling rate would show if there is one, with more than one
  window behind each row.
- **N = 365 has a date on it.** The first films cross it on 2027-08-11. If the 5.6% a month
  measured here held for a year, about half the August cohort would still be quiet then, and some
  2,800 films would leave the index within a week, by default. This needs deciding again before
  that, with the longer data.
- **One N serves two consumers with different costs.** For the seed query and the refresh, a
  dormant film costs a later detection. For retrieval it costs a story. A window of 45 to 60 days
  would be right for the first and is what the saturation figures ask for; the second is what
  stops it. Giving retrieval a way to reach a dormant film, or its own longer window, would let
  the sweep's side take the short N. That changes ADR-0015's single predicate and is not this
  ticket's to decide.
- **Saturation does not get relief from N before August 2027.** The fourth T/K pass (NEU-2742)
  should not wait on it.

## What this note does not cover

- **The snapshot is 20 days old**, the same one NEU-1091 used. Its last run is 2026-11-13.
- **Nothing past 94 days of quiet**, for the reason under [The horizon](#the-horizon).
- **Whether saturation is costing links today.** The replay says how much saturation each N
  removes, not how many right films the cap is discarding at 55.7%. NEU-1091 could not say
  either; it needs the tuning grid, and `ingest.link_retrieval_probe` is empty. A short N could
  gain links there as well as lose them here, and only the loss is measured.
- **One cohort, one window.** The rates for 60 quiet days come from the August cohort over five
  weeks that include a film market.
- **The sweep's runtime after the weekly walk.** The snapshot predates NEU-2704.
- **The lost links were not read beyond their headlines**, and "linked" is the classifier's
  verdict, with the precision NEU-1091 sampled (58 of 60).
- **Index build times are from the dev container**, three builds each, fastest kept.
