# NEU-2703 — Spike: can a daily TMDB movie-export diff replace most of the seed-person sweep?

**Ticket:** NEU-2703 · **ADRs:** `../adr/0013-entity-scoped-enumeration-over-the-changes-feed.md`
(amended by this spike), `../adr/0031-prefect-schedules-the-jobs-from-a-worker-and-a-deploy-is-gated-on-live-runs.md`
decision 9 · **Follow-up:** NEU-2704 · **Data:**
`../measurements/2026-12-01-neu-2703-export-max-ids.csv` · **Pattern:** tvbf
`src/tvbf/tmdb/export.py`

This was a measurement ticket. It produces this doc, an amendment to ADR-0013 and a follow-up
ticket. **No file under `src/` changes.**

"TMDB's movie export" below means TMDB's daily id file,
`files.tmdb.org/p/exports/movie_ids_MM_DD_YYYY.json.gz`. It is not the glossary's **Data
export**, which is a user's account download. The **person walk** is enumerate's
`/person/{id}/movie_credits` request for every enumerated person.

## Answer

**Yes: adopt the hybrid.** The sweep makes about 42,600 TMDB requests a day, and about 34,000
of them are enumerate's. The hybrid cuts enumerate to about 9,300 and the whole sweep to about
17,900, a 58% cut. Detection gets no slower for 85% of what the sweep admits today, provided the
export diff runs after TMDB publishes the day's file (about 07:17 UTC). If it runs at today's
05:00 slot, new films arrive a day later. The other 15% wait up to a week, about 3.4 films a
day.

The hybrid is not quite the one the ticket described. Question 1 found a third source of
admissions that neither "new film" nor "late attachment" covers: **people who have just become
seeds**. They are a third of all admissions. Catching them needs one request per person on the
day the person joins the seed set, not a daily walk over everyone. The sweep's credits snapshot
table (ADR-0031 decision 9) already records when each person was last asked. So the daily full
walk is replaced by three paths:

1. **The export diff, daily.** Ids in today's movie export that were not in yesterday's are
   fetched once with `/movie/{id}?append_to_response=credits`, and judged by the existing
   admission bar. About 700 requests a day.
2. **A person walk on a staggered weekly cadence.** A person is walked when they have no
   snapshot, or when theirs is older than their own re-walk interval. The interval is about 7
   days, offset per person so that a seventh of the seed set comes due each day. New seeds and
   new follows have no snapshot, so they are walked the day they appear. About 4,400 requests a
   day.

   This is a **new setting beside `SWEEP_ENUMERATE_REUSE_HOURS`, not a longer value of it.**
   The reuse window is a resume mechanism: `configuration.py:104-112` refuses it at 24 hours or
   more, and CONTEXT.md's **Credits snapshot** says it is not a cache. Both exist to protect
   ADR-0013's daily walk, which this spike amends. §3 lists what NEU-2704 has to change with it.
3. **Disappeared ids as a cheap signal for missing films.** A catalog film whose id leaves the
   export is checked with one request. A 404 makes it **missing** in the glossary's sense, with
   no wait for the refresh phase to reach it. The gain is small: about 1.6 catalog films a day.

The refresh phase (about 8,600 requests a day) is out of this spike's scope and does not change.

## 1. Where the sweep's admissions come from

**Window:** the 44 sweep runs from 2026-10-01 to 2026-11-13. Every one succeeded. They averaged
2.96 h and 23.3 admissions each (median 21, range 10–37).

**Data:** the local database's copy of prod, last refreshed 2026-11-13. Prod was not queried
directly: the permission classifier refused container discovery on the prod host, and refused
`task db:refresh`. The 44-day window is inside the copy, so this does not change the answer.

**Which films the sweep admitted.** Nothing records "admitted by the sweep" on a film. A film
whose `created_at` falls inside a sweep run's `[started_at, finished_at]` was admitted by that
run, because the sweep is the only job that writes films between 05:00 and about 08:03 UTC.
(On 2026-11-10, providers ended at 04:02 and tmdb started at 09:00.) This finds 1,024 films.
The run rows' detail lines sum to 1,025 admissions, so the identification holds.

**When each film was created on TMDB.** TMDB assigns movie ids in sequence. Every daily export
from 2026-08-31 to 2026-11-30 (92 files) was streamed for its highest id and its line count.
That series is committed as `../measurements/2026-12-01-neu-2703-export-max-ids.csv`, because
TMDB deletes the files after three months. The highest id rises every day. So a film's creation
day is the first export whose highest id reaches its id, and an id below the first file's
highest id was created before 2026-08-31. Of the admitted films, 995 of 1,024 are in the
2026-11-30 export, and the other 29 have left it since.

| Days from TMDB creation to admission | Films | Share |
|---|---|---|
| 0–1 | 531 | 51.9% |
| 2–7 | 21 | 2.1% |
| 8–30 | 32 | 3.1% |
| over 30, created inside the export range | 26 | 2.5% |
| created before 2026-08-31 | 414 | 40.4% |

Of the 531 films in the first row, 445 were admitted the same day they first appeared in an
export, and 86 a day later.

**Why an older film was admitted.** For each admitted film, the query below finds the earliest
time any of its seed-grade people held a seed-grade credit on *another* film. That time is the
first `film_credit_change` `added` row for the credit, or else that film's `created_at`. If the
earliest is within 2 days before the admission, the film was reached only by **new seeds**:
people who joined the seed set because another film had just been ingested, and whose undated
back catalog came with them. This is how the seed set expands itself (ADR-0013,
*Consequences*). Run it with `psql -tA -F $'\t'` against a database holding the window:

```sql
with s as (select started_at, finished_at from ingest.ingest_run
           where kind = 'sweep' and started_at >= '2026-10-01' and started_at < '2026-11-14'
             and finished_at is not null),
adm as (select f.id, f.tmdb_id, s.started_at as admitted_at
        from catalog.film f join s on f.created_at between s.started_at and s.finished_at),
sg as (select c.film_id, c.person_id from catalog.film_credit c
       where (c.credit_type = 'crew' and c.job in ('Director', 'Writer', 'Screenplay'))
          or (c.credit_type = 'cast' and c.credit_order is not null and c.credit_order < 5)),
seed_since as (
  select a.id as film_id, sg.person_id,
         min(coalesce((select min(ch.changed_at) from catalog.film_credit_change ch
                       where ch.film_id = y.id and ch.person_id = sg.person_id
                         and ch.change = 'added'),
                      y.created_at)) as since
  from adm a join sg on sg.film_id = a.id
  join sg sg2 on sg2.person_id = sg.person_id and sg2.film_id <> a.id
  join catalog.film y on y.id = sg2.film_id
  group by a.id, sg.person_id)
select a.tmdb_id, coalesce(min(ss.since)::text, ''), a.admitted_at
from adm a left join seed_since ss on ss.film_id = a.id
group by a.id, a.tmdb_id, a.admitted_at;
```

Each admission takes the first category that matches, in this order. This is the
classification run over that query's rows and the committed CSV:

```python
import bisect, csv, datetime as dt

rows = list(csv.DictReader(open("docs/measurements/2026-12-01-neu-2703-export-max-ids.csv")))
days = [dt.date.fromisoformat(r["export_date"]) for r in rows]
max_ids = [int(r["max_id"]) for r in rows]

def category(tmdb_id: int, earliest_seed: dt.datetime | None, admitted_at: dt.datetime) -> str:
    k = bisect.bisect_left(max_ids, tmdb_id)            # first export holding the id
    lag = None if k == 0 else (admitted_at.date() - days[k]).days
    if lag is not None and lag <= 1:
        return "A"
    if earliest_seed is not None and earliest_seed >= admitted_at - dt.timedelta(days=2):
        return "B"
    if earliest_seed is None:
        return "C"
    return "D" if lag is not None and lag <= 30 else "E"
```

| Category | Films | Share | Caught by |
|---|---|---|---|
| **A.** New film, admitted 0–1 days after it appeared on TMDB | 531 | 51.9% | the export diff |
| **B.** Reached only by people who became seeds ≤2 days before | 344 | 33.6% | walking each new seed once |
| **C.** No seed-grade credit on any other film: reached through a followed person | 9 | 0.9% | walking a new follow, or the weekly walk |
| **D.** Film created 2–30 days before, reached by an established seed | 30 | 2.9% | only the weekly walk |
| **E.** Older film, reached by an established seed | 110 | 10.7% | only the weekly walk |

**The late-attachment share is 13.7%: D + E, 140 films in 44 days, 3.2 a day.** These films
were reached through a person who was already a seed, after the film existed. That is broader
than the ticket's "a seed person newly attached": it also covers a film whose status, date or
billing changed later. Only a walk over established seeds' credits finds any of them. With C,
which a new follow can usually catch, the films the hybrid finds more slowly are 14.6% (149
films, 3.4 a day).

The method has limits:

- **Seed membership is approximated.** The query reads today's `film_credit`, and does not ask
  whether the other film was active or dormant at the time. A person counted as an established
  seed may have been outside the seed set. That would move films from D and E into B, which
  makes the hybrid's case stronger, not weaker.
- **Category A assumes the credits are present when the film first appears.** The sweep found
  every A film within a day of its creation, so the seed credit was there within that day. A
  single fetch made when the film enters the export could still come before the credit. The
  weekly walk catches any film that misses, at most 7 days later.

## 2. How big the daily diff is

Eight consecutive exports, 2026-11-23 to 2026-11-30, give seven diffs:

| Export | Ids | New | New above yesterday's max id | Disappeared | Of new: `video` | Id space growth |
|---|---|---|---|---|---|---|
| 11-24 | 1,278,578 | 681 | 680 | 334 | 33 | 1,745 |
| 11-25 | 1,278,975 | 744 | 743 | 347 | 25 | 1,868 |
| 11-26 | 1,279,094 | 698 | 698 | 579 | 27 | 2,868 |
| 11-27 | 1,279,583 | 728 | 722 | 239 | 30 | 2,079 |
| 11-28 | 1,279,968 | 638 | 633 | 253 | 34 | 1,977 |
| 11-29 | 1,280,267 | 614 | 614 | 315 | 47 | 1,944 |
| 11-30 | 1,280,874 | 892 | 888 | 285 | 32 | 2,134 |

- **New ids per day: median 698, max 892, min 614.** Nearly all are above the previous day's
  highest id, so they are new films, not old ones reappearing. None is `adult`, because the
  export leaves adult titles out. TMDB issues about 2,000 ids a day, and about two thirds of
  them never reach the file. That is TMDB's filtering, and it costs us nothing.
- **Disappeared ids per day: median 315, max 579.** None of the 2,352 ids that disappeared
  during the week returned by 2026-11-30. 11 of them (about 1.6 a day) were catalog films.
  Today the refresh phase finds those when TMDB answers 404, and the dormant cadence then
  re-checks the tombstone (NEU-1124). Of the catalog's 12,681 films, 292 are absent from the
  2026-11-30 export, and 226 of those were already tombstoned. Disappearance is a hint, not
  proof: a film is **missing** only on a 404, so the hybrid spends one request to confirm.
- **Cost of fetching the new ids:** one `/movie/{id}?append_to_response=credits` each, so about
  700 requests a day (892 on the worst day measured). Skipping `video` entries saves about 30.
  The export itself costs no API request and needs no key.

**When the file appears.** `Last-Modified` read about 07:17–07:20 UTC on the four files checked
(2026-08-31, 09-01, 09-02 and 11-30). Four samples are not a guarantee. tvbf's
`fetch_series_export` walks back a day when today's file is missing, and NEU-2704 should do the
same. A job at 05:00 sees only yesterday's file, so a film created after that file was cut is
found a day later than today's sweep finds it. To keep today's speed for category A, the diff
runs after the file is published and before `daily` at 09:00. tvbf's truncation checks and
plausibility floors (`_MIN_FEED_ABSOLUTE`, `_MIN_FEED_RELATIVE`) apply here unchanged. Without
them, a truncated file read as complete would look like thousands of disappearances.

## 3. Is the hybrid worth it?

**Request count, average per day over the window.** Today's numbers come from the sweep runs'
detail lines: seeds requested, candidates judged (`candidates − already_known`, one
`/movie/{id}` each), and refresh.

| Path | Today | Hybrid |
|---|---|---|
| Export diff: new ids with credits | 0 | ~700 |
| Person walk | 29,754 (every person, daily) | ~4,390 (137 new seeds, plus 29,754 ÷ 7) |
| Candidate details (judge loop) | 4,247 | 4,247, unchanged (see below) |
| **Enumerate subtotal** | **~34,000** | **~9,300 (−73%)** |
| Refresh (out of scope) | 8,592 | 8,592 |
| **Sweep total** | **~42,600** | **~17,900 (−58%)** |

At today's rate, 17,900 requests take about 1.2 h instead of 2.96 h.

- **The 137 new seeds a day** is the gross number of people whose first seed-grade credit
  appeared in the window: 6,010 in 44 days. It is an upper bound, because it ignores whether the
  film was active.
- **The judge loop is left as it is**, so the hybrid's figure is conservative. It currently spends
  about 4,250 requests a day re-fetching `/movie/{id}` for candidates that fail the status bar.
  The status-skip count barely moves (4,258–4,286 per run), which suggests the same films every
  day, though this spike did not check film by film. If so, caching that verdict would cut most
  of those requests, whatever is decided here. That is a separate ticket.

**How quickly films are found:**

| Category | Share | Today (05:00 sweep) | Hybrid, with the diff after ~07:20 UTC |
|---|---|---|---|
| A, new film | 51.9% | the first sweep after creation | the first diff after the film enters the file: the same day |
| B, new seed | 33.6% | the next sweep | the next run, since a new seed has no snapshot |
| C, followed person | 0.9% | the next sweep | the next run for a new follow, otherwise within 7 days |
| D and E, late attachment | 13.7% | the next sweep | within 7 days, about 3.5 on average |

If the diff stays at 05:00 instead, row A arrives a day later than today.

**How it fits ADR-0031 decision 9.** Decision 9 made enumerate save a credits snapshot per person
and reuse the fresh ones, so a dead run resumes. The hybrid reads the same table for a second
purpose: which people are due a walk. That is a change of meaning, and NEU-2704 has to make it
explicitly:

- **The boot guard stays, and a new setting sits beside it.** `SWEEP_ENUMERATE_REUSE_HOURS`
  keeps its resume meaning and its `0 <= x < 24` guard (`configuration.py:104-112`). The re-walk
  interval is its own setting, in days. The guard's reason, "tomorrow's sweep would … stop
  walking the seed set (ADR-0013)", is what the ADR-0013 amendment changes, so the guard's
  message and AGENTS.md's paragraph on it are rewritten to point at the amendment.
- **Per-person cutoffs.** `load_fresh_snapshots` and `prune_stale_snapshots` (`snapshots.py`)
  both take one cutoff today, shared through one `fresh_after` (`enumerate_phase.py:158`, used
  again for the prune). Staggering needs a per-person cutoff on load. The prune can only remove
  snapshots older than the longest interval.
- **The glossary.** CONTEXT.md's **Credits snapshot** ("freshness is shorter than a day on
  purpose"; "_Avoid_: cache") and **Sweep** (enumerate as "walk seed people's credits") are
  rewritten for the new cadence and the export diff. **Missing** stays as it is, because a
  disappearance is confirmed with a 404.

**Stagger, not a weekly batch.** Without an offset, every snapshot from one full walk comes due
on the same day, and that run is a 30,000-request walk again. An offset per person, such as
`person_id mod 7` days, gives a steady seventh each day.

## Recommendation

**Adopt the hybrid.** That means a daily export diff for new films run after the file is
published, a person walk cut to new seeds plus a staggered seventh of everyone else, and
disappeared ids used as a cheap signal for missing films. It takes about 25,000 of the sweep's
~42,600 daily requests off the TMDB budget shared with tvbf (NEU-2688), and cuts the run to
about 1.2 h. The cost is a delay of up to a week on about 3.4 films a day.

The other two options were weaker:

- **Change nothing.** This keeps the request bill that started the ticket, and the slowest
  path, to find 15% of admissions a few days sooner.
- **Export only for tombstones and popularity.** This captures the smallest part of the value.
  The tombstone signal is about 1.6 films a day, and the sweep's details fetch already writes
  popularity.

ADR-0013's argument against `/movie/changes` still holds. A changed id carries no pre-filter,
and the changes feed is TMDB's *edit* rate over the whole back catalog. The export diff is
different in the one way that matters: it costs one request per film TMDB *created*, about 700
a day, and the sweep already admits half of what it finds from exactly that set. ADR-0013 is
amended to record this.

NEU-2704 is the build.
