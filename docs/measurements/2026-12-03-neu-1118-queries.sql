-- NEU-1118 — the dormancy window N and the dormant refresh cadence.
--
-- Read-only. The quiet-stretch figures in 2026-12-03-neu-1118-dormancy-window.md come from this
-- file, run against a prod-refreshed local database:
--
--   docker exec -i tbc_postgresql_db psql -U root -d upmovies \
--     < docs/measurements/2026-12-03-neu-1118-queries.sql
--
-- The working-set sizes and the link replay in that note come from probe_dormancy.py, which
-- runs the production index builder and seed query. Section A repeats the dormant counts in
-- SQL so the two can be checked against each other.
--
-- Definitions, all from `catalog/queries.py::dormant_film_clause`:
--
--   * A **signal** is a film's admission (`film.created_at`), a `catalog.film_field_change`
--     row, or a story linked to it (`coalesce(linked_at, created_at)`).
--   * A **quiet stretch** runs from one signal to the film's next, or to the snapshot. Only
--     the part of a film's history in which it was undated is counted, up to the first time
--     TMDB gave it a date: a dated film is never dormant. Signals at one instant are one
--     signal, and a story outranks a change there (`max(kind)` below, which works because
--     'story' sorts after 'change' and 'admission').
--   * A film is dormant at N when its last signal is more than N days before midnight UTC of
--     the day in question, which is how the clause compares it (`today - N days`, a date).
--     Sections A3, C and D count that way. Section B measures quiet stretches by elapsed time.
--
-- To re-run on a later snapshot, move :as_of (exclusive: the day after the last run).

\set as_of '2026-11-14'
\pset footer off
set timezone = 'UTC';

-- `afm` marks a story whose headline names the American Film Market, which fell in the last
-- two weeks of this snapshot. Section B3 uses it to say how far that one event moves the rates.
create temp table signal as
select f.id as film_id, f.created_at as at, 'admission' as kind, false as afm from catalog.film f
union all
select c.film_id, c.changed_at, 'change', false from catalog.film_field_change c
union all
select s.film_id, coalesce(s.linked_at, s.created_at), 'story',
       s.title ilike '%AFM%' or s.title ilike '%american film market%'
from news.story s where s.film_id is not null;
create index on signal (film_id, at);

-- Until when each film was undated: the snapshot if it still is, else the first time TMDB gave
-- it a date. A film that never had a NULL release_date is not in this table.
create temp table undated_span as
select f.id as film_id,
       case when f.release_date is null then :'as_of'::timestamptz
            else (
                select min(c.changed_at) from catalog.film_field_change c
                where c.film_id = f.id and c.field = 'release_date'
                  and (c.old_value is null or c.old_value = 'null'::jsonb)
            )
       end as undated_until
from catalog.film f;
delete from undated_span where undated_until is null;

create temp table stretch as
select film_id, at as start_at,
       lead(at) over w as end_at, lead(kind) over w as end_kind, lead(afm) over w as end_afm,
       undated_until
from (
    select s.film_id, s.at, max(s.kind) as kind, bool_or(s.afm) as afm, u.undated_until
    from signal s join undated_span u on u.film_id = s.film_id
    where s.at <= u.undated_until
    group by s.film_id, s.at, u.undated_until
) distinct_signal
window w as (partition by film_id order by at);

\echo
\echo == A. The snapshot ==
\echo
\echo A1. Films, in play, and undated in play
select count(*) as films,
       count(*) filter (where in_play) as in_play,
       count(*) filter (where in_play and release_date is null) as undated_in_play
from (
    select f.release_date,
           (f.release_date is null or f.release_date >= :'as_of'::date)
           and (f.status is null or f.status not in ('Released', 'Canceled')) as in_play
    from catalog.film f
) film;

\echo A2. Undated films in play, by the week they were admitted (the horizon: nothing can be seen
\echo     quiet for longer than the largest cohort has existed)
select date_trunc('week', f.created_at)::date as admitted_week, count(*) as films
from catalog.film f
where f.release_date is null and (f.status is null or f.status not in ('Released', 'Canceled'))
group by 1 order by 1;

\echo A3. Dormant films in play at each N (cross-check for probe_dormancy.py)
select n as n_days, count(*) as dormant
from unnest(array[30, 45, 60, 75, 90, 120, 180, 365]) n
join catalog.film f
  on f.release_date is null and (f.status is null or f.status not in ('Released', 'Canceled'))
 and greatest(
         f.created_at,
         (select max(s.at) from signal s where s.film_id = f.id)
     ) < :'as_of'::date - n
group by n order by n;

\echo A4. Sweep runs: seed people and duration, first run of each week
select distinct on (date_trunc('week', started_at))
       started_at::date as run,
       date_trunc('minute', finished_at - started_at) as duration,
       substring(detail from 'enumerate: (\d+) seeds') as seed_people,
       substring(detail from 'refresh: (\d+)/') as refreshed
from ingest.ingest_run
where kind = 'sweep' and status = 'succeeded' and started_at < :'as_of'
order by date_trunc('week', started_at), started_at;

\echo A5. The last sweep run: seed people, and films the refresh phase selected (one request each)
select started_at::date as run,
       date_trunc('minute', finished_at - started_at) as duration,
       substring(detail from 'enumerate: (\d+) seeds') as seed_people,
       substring(detail from 'refresh: \d+/(\d+)') as refresh_selected
from ingest.ingest_run
where kind = 'sweep' and status = 'succeeded' and started_at < :'as_of'
order by started_at desc limit 1;

\echo
\echo == B. How often a quiet film comes back ==
\echo
\echo B1. Of quiet stretches that reached d days with 30 more days observable, the share ended by
\echo     a signal within those 30 days, and by which kind
select d as quiet_days,
       count(*) as at_risk,
       count(*) filter (where ended) as ended_in_30,
       round(100.0 * count(*) filter (where ended) / count(*), 2) as pct,
       count(*) filter (where ended and end_kind = 'story') as by_story,
       round(100.0 * count(*) filter (where ended and end_kind = 'story') / count(*), 2)
           as pct_by_story,
       count(*) filter (where ended and end_kind = 'change') as by_change
from (
    select d, end_kind, end_at <= start_at + make_interval(days => d + 30) as ended
    from stretch, unnest(array[0, 14, 30, 45, 60]) d
    where start_at + make_interval(days => d + 30) <= undated_until
      and (end_at is null or end_at > start_at + make_interval(days => d))
) at_risk
group by d order by d;

\echo B2. Signals on undated films in the last 28 days of the snapshot, by how long the film had
\echo     been quiet when the signal arrived
select end_kind as signal,
       count(*) as total,
       count(*) filter (where quiet <= 30) as up_to_30,
       count(*) filter (where quiet > 30 and quiet <= 45) as d30_45,
       count(*) filter (where quiet > 45 and quiet <= 60) as d45_60,
       count(*) filter (where quiet > 60 and quiet <= 75) as d60_75,
       count(*) filter (where quiet > 75 and quiet <= 90) as d75_90,
       count(*) filter (where quiet > 90) as over_90
from (
    select end_kind, extract(epoch from end_at - start_at) / 86400 as quiet
    from stretch where end_at >= :'as_of'::timestamptz - interval '28 days'
) ended
group by 1 order by 1 desc;

\echo B3. B1 again for the story endings, with the ones whose headline names the American Film
\echo     Market taken out. Only the 60-day row can contain them: every stretch that long belongs
\echo     to the August cohort, observed from October to mid-November.
select d as quiet_days,
       count(*) as at_risk,
       count(*) filter (where ended and end_kind = 'story') as by_story,
       count(*) filter (where ended and end_kind = 'story' and end_afm) as afm_headline,
       round(100.0 * count(*) filter (where ended and end_kind = 'story' and not end_afm)
             / count(*), 2) as pct_by_story_without_afm
from (
    select d, end_kind, end_afm, end_at <= start_at + make_interval(days => d + 30) as ended
    from stretch, unnest(array[0, 14, 30, 45, 60]) d
    where start_at + make_interval(days => d + 30) <= undated_until
      and (end_at is null or end_at > start_at + make_interval(days => d))
) at_risk
group by d order by d;

\echo B4. Links to undated films by week (the market opened in the week of 2026-11-02)
select date_trunc('week', s.linked_at)::date as week, count(*) as links
from news.story s
join undated_span u on u.film_id = s.film_id and u.undated_until >= s.linked_at
where s.film_id is not null and s.linked_at >= :'as_of'::timestamptz - interval '70 days'
group by 1 order by 1;

\echo
\echo == C. The links a 60-day window would have cost ==
\echo

-- One row per story linked in the last 28 days to a film that was undated at the time.
--   prev_signal: the film's last signal before the story. A link made by the same run (inside
--     12 hours) is not one: it was not there when the run built its index.
--   prev_older: the same, also ignoring a TMDB change recorded in those 12 hours. The sweep runs
--     four hours before the link run, so such a change is one that morning's refresh found.
--   revived_at / revived_by: the end of the film's latest quiet stretch of more than 60 days,
--     if it ended more than 12 hours before the story.
--   run_day: midnight of the day the story was judged, which is what the clause counts from.
create temp table undated_link as
select s.id, s.film_id, s.source, s.title, s.linked_at,
       date_trunc('day', s.linked_at) as run_day,
       s.title ilike '%AFM%' or s.title ilike '%american film market%' as afm,
       (select max(p.at) from signal p
         where p.film_id = s.film_id
           and (p.at < s.linked_at - interval '12 hours'
                or (p.kind <> 'story' and p.at < s.linked_at))) as prev_signal,
       (select max(p.at) from signal p
         where p.film_id = s.film_id and p.at < s.linked_at - interval '12 hours') as prev_older,
       revival.end_at as revived_at, revival.end_kind as revived_by
from news.story s
join undated_span u on u.film_id = s.film_id and u.undated_until >= s.linked_at
left join lateral (
    select st.end_at, st.end_kind from stretch st
    where st.film_id = s.film_id and st.end_at - st.start_at > interval '60 days'
      and st.end_at < s.linked_at - interval '12 hours'
    order by st.end_at desc limit 1
) revival on true
where s.film_id is not null and s.linked_at >= :'as_of'::timestamptz - interval '28 days';

\echo C1. Links in the last 28 days, and how those to undated films stood against a 60-day window
select (select count(*) from news.story a
         where a.film_id is not null
           and a.linked_at >= :'as_of'::timestamptz - interval '28 days') as all_links,
       count(*) as to_undated_films,
       count(*) filter (where run_day - prev_signal > interval '60 days') as no_signal_in_60,
       count(*) filter (where run_day - prev_signal > interval '60 days' and afm)
           as of_which_afm_headline,
       count(*) filter (where run_day - prev_signal <= interval '60 days'
                          and run_day - prev_older > interval '60 days')
           as only_a_change_that_morning,
       count(*) filter (where run_day - prev_older <= interval '60 days'
                          and revived_by = 'change') as after_a_change_revival,
       count(*) filter (where run_day - prev_older <= interval '60 days'
                          and revived_by = 'story') as after_a_story_revival
from undated_link;

\echo C2. The links with no signal in 60 days, by feed, beside every link from that feed
select l.source as feed, count(*) as lost_links,
       (select count(*) from news.story a
         where a.film_id is not null and a.source = l.source
           and a.linked_at >= :'as_of'::timestamptz - interval '28 days') as all_links
from undated_link l
where l.run_day - l.prev_signal > interval '60 days'
group by l.source order by 2 desc;

\echo C3. The same links, one row each: the film, its TMDB status, days quiet, feed and headline
select f.title as film, f.status,
       round(extract(epoch from l.run_day - l.prev_signal) / 86400) as quiet_days,
       l.source as feed, left(l.title, 100) as headline
from undated_link l join catalog.film f on f.id = l.film_id
where l.run_day - l.prev_signal > interval '60 days'
order by f.title, l.linked_at;

\echo
\echo == D. What the dormant refresh cadence governs ==
\echo
\echo D1. Links that followed a TMDB change which ended a quiet stretch of more than 60 days: how
\echo     long before the story the change was recorded. A dormant film is read once per cadence,
\echo     so a change this recent is one a slower cadence may not have found in time.
select count(*) filter (where run_day - prev_older > interval '60 days') as that_morning,
       count(*) filter (where revived and gap <= interval '7 days') as within_7_days,
       count(*) filter (where revived and gap > interval '7 days' and gap <= interval '14 days')
           as d7_14,
       count(*) filter (where revived and gap > interval '14 days') as over_14_days
from (
    select run_day, prev_older, linked_at - revived_at as gap,
           run_day - prev_older <= interval '60 days' and revived_by = 'change' as revived
    from undated_link
    where run_day - prev_signal <= interval '60 days'
) saved;

\echo D2. Which fields the changes that end a quiet stretch of more than 60 days touch
select c.field, count(*) as changes
from stretch st
join catalog.film_field_change c on c.film_id = st.film_id and c.changed_at = st.end_at
where st.end_kind = 'change' and st.end_at - st.start_at > interval '60 days'
group by 1 order by 2 desc;

\echo D3. Films tombstoned as missing from TMDB: the other thing on this cadence (NEU-1124)
select count(*) as tombstoned from catalog.film where tmdb_missing_at is not null;
