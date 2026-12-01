# Discover undated films by walking tracked people's credits, not the TMDB changes feed

**Status:** accepted

## Context

`/discover/movie` enumerates by `primary_release_date`, and a date-range filter cannot match a
film with no date. Undated, just-announced projects are therefore structurally unreachable — the
gap the prerelease ingestion spec named **Path B** and documented as out of scope. The spike
NEU-285 carried two candidate approaches forward: polling TMDB's `/movie/changes` feed, or
following people and production companies we already track.

Two facts, confirmed against the API surface and the current catalog, decide it.

**The changes feed has no pre-filter.** `/movie/changes` returns `{id, adult}` per record and
nothing else. There is no title, no status, no popularity — so every changed id costs a full
`/movie/{id}` details fetch *before* it can be judged. At the configured 40 req/10 s that is
hours per day for a payload that is overwhelmingly back-catalog metadata edits. The cost is
proportional to *TMDB's* churn, which we neither control nor care about.

**Person credits are one request for a whole filmography.** `/person/{id}/movie_credits` returns
every film a person is attached to, undated entries included, in a single call. Cost is
proportional to *our own* catalog. Better still, the entities we already track *are* the relevance
prior: a film a director we track has just been attached to is, by construction, a film our users
would care about. `catalog.film_credit` is already populated, so no new upstream data is needed.

Production companies were evaluated on the same terms and fail them. There is no undated-only
discover filter, so company enumeration means paging a company's entire filmography with the date
bounds dropped — sorted by popularity, while the undated films we want sit at the bottom. For an
indie that is one page; for Universal it is 100+ pages of released back catalog. The cost
concentrates on the majors, whose slate entries are also the least informative.

## Decision

Discover undated films by **enumerating the credits of seed people** — anyone holding a
director, writer (`Writer`/`Screenplay`), or top-5-billed-cast credit on an active, non-dormant
film. 7,519 distinct people today, ~31 minutes per sweep.

The changes feed is **rejected, not deferred**. Companies are excluded on the paging economics
above; their projects are reached through their directors and stars anyway.

## Considered alternatives

- **`/movie/changes` polling.** Rejected on the pre-filter argument: unbounded cost we do not
  control, spent almost entirely on records irrelevant to an upcoming-film tracker.
- **A hybrid — changes feed narrowed by some cheap signal.** Rejected: there is no cheap signal
  to narrow it *by*. The payload carries only an id and an adult flag.
- **Company-seeded discover.** Rejected — see above.
- **Producers as a seed grade.** Rejected: 2,191 additional people whose attachment is the
  weakest signal of the available roles. An EP credit travels far and says little about whether
  a project is real.
- **A popularity floor on undated candidates.** Not viable: the catalog's p10 popularity is 1.22,
  sitting on the existing 1.0 discover floor, and undated films are far below it by definition.

## Consequences

- **Discovery is reflexive.** We can only find films adjacent to what we already track; a debut
  director's first project at an unknown company is invisible. Accepted as a v1 boundary, and
  better than ingesting everything TMDB touched and hoping a relevance bar holds.
- **The seed set is self-expanding** — admitted films contribute their own credits as seeds.
  Bounded by dormancy (ADR-0015), which removes dead films' credits from the seed query.
- Sweep runtime is linear in the seed count, so the seed set's size is an operational number to
  watch, not a static one.

## Amendment (2026-09-20, NEU-1416 planning; D-50)

The enumeration set is the seed people **plus every live person some user follows at coverage
`any`**. Their non-seed undated credits reach candidates under a fourth tranche,
`SWEEP_ADMIT_FOLLOWED`, behind the same status filter and corroboration bar. This does not widen
seed grade — the NEU-1090 measurement against a top-3 cut stands, and producers stay out — it
adds a second admission rule beside it: a follow is a user saying this person is worth a
request, which is the relevance prior this ADR chose people for in the first place. The set is
small (people followed that widely, one request each) and bounded by the follow graph rather than
by dormancy.

## Amendment (2026-12-01, NEU-2703; to be built by NEU-2704)

New films are found from **TMDB's daily movie export**, not only through the person walk. The
daily walk over every enumerated person becomes a staggered weekly one, plus a same-day walk of
each new seed and new follow.

The decision above stands: discovery is still entity-scoped, and `/movie/changes` is still
rejected. The export is a different signal. It is a static file listing every non-adult film
id, it costs no API request, and the ids in today's file that were not in yesterday's are the
films TMDB **created** that day. That is about 700 a day (median of 7 diffs, 2026-11-24 to
11-30), not the edit rate over the whole back catalog that sank the changes feed. Each new id
costs one `/movie/{id}?append_to_response=credits`, judged by the same admission bar.

What changed is the measurement. Over 44 sweep runs (2026-10-01 to 2026-11-13, 1,024
admissions), 51.9% of admissions were films created on TMDB 0–1 days before. 33.6% were reached
only by people who had joined the seed set in the 2 days before. 13.7% were late attachments to
an established seed's film, and 0.9% were reached through a followed person. Walking all
~30,000 people daily, about 30,000 requests a day, was paying mostly for those last 14.6%.
The measurements are in `docs/specs/NEU-2703-movie-export-diff-spike.md`.

The daily walk's place is taken by a per-person re-walk interval of about 7 days, staggered so
that a seventh of the people come due each day. It reads the sweep's credits snapshots (ADR-0031
decision 9) for when each person was last asked. It is a separate setting from the snapshot
reuse window, which keeps its resume meaning and its under-a-day bound. Where that bound's
rationale cites this ADR's daily walk, it now cites this amendment.

The cost is speed for that 14.6%. A late attachment to an established seed's film is found
within 7 days, not the next morning: about 3.4 films a day, and accepted. Everything else is
found as fast as today, provided the export diff runs after TMDB publishes the day's file (about
07:17 UTC). At the 05:00 slot, new films arrive a day later.

### As built (NEU-2704)

The amendment shipped as written, with these specifics and differences:

- **The stagger is a walk day per person**: the days on which `(today − person_id) mod
  SWEEP_ENUMERATE_REWALK_DAYS` is 0 (default 7). On their walk day a person's snapshot is
  reused only inside the resume window (`SWEEP_ENUMERATE_REUSE_HOURS`), so a rerun of a dead
  run still resumes. On any other day it is reused until it is a whole cycle old, which is
  also what walks a person the day after a failed walk-day run. The prune removes only
  snapshots older than the cycle. `1` is the daily walk.
- **The sweep moved to 07:30 UTC** rather than a separate slot for the diff, keeping one job
  and one run row. The diff runs inside the enumerate phase after the person walk, so it
  downloads the file about 20 minutes after the run starts, and before the walk's candidates
  are judged, so an abort in that loop does not cost it.
- **The diff compares the latest published file with the one published before it**, and keeps
  no cursor between runs. A day the diff fails, or a day TMDB publishes late enough that the
  next diff starts from a later file, leaves that day's new films to the weekly walk, which
  finds any a seed person reaches within the cycle. A file published after the diff runs
  means the run walks back and diffs the previous pair again: about 700 requests, the films
  it admitted the day before costing none.
- **A walked candidate's own credits join its tally.** The judge's `/movie/{id}` fetch carries
  the film's credits, and they are folded into the walk's tally before the bar is applied. A
  snapshot older than the film cannot name it, so without this a film created yesterday would
  be counted only through the people walked today, and judged on fewer corroborators and
  weaker roles than the export diff would give it.
- **Floors and a ceiling.** Each file must hold at least 1,000,000 ids (1,280,874 on
  2026-11-30) and at least 95% of the other file's count. A diff of more than 5,000 new ids
  (the measured week ran 614–892) is refused rather than spent. A refused, truncated or
  unpublished diff writes nothing, tombstones nothing, and is reported on the run's detail
  line; the walk runs regardless. `SWEEP_EXPORT_DIFF_ENABLED` switches the diff off.
- **What a new id costs.** `video` entries, ids already in the catalog, and ids the walk
  already reached cost no request. The rest are fetched with the sweep's existing
  `/movie/{id}` call, which appends `credits` along with the release dates and alternative
  titles admission writes: still one request per film.
- **Disappeared ids.** Only catalog films not already tombstoned are asked about; a tombstoned
  film keeps the refresh phase's dormant re-check cadence (NEU-1124).
