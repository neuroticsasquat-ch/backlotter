-- NEU-1123 — the catalog-event backlog window, SWEEP_EVENT_LOOKBACK_DAYS.
--
-- Read-only. Every figure in 2026-12-03-neu-1123-event-lookback-window.md comes from this file,
-- run against a prod-refreshed local database:
--
--   docker exec -i tbc_postgresql_db psql -U root -d upmovies \
--     < docs/measurements/2026-12-03-neu-1123-queries.sql
--
-- Definitions:
--
--   * A **catalog-sourced event** is counted here by where it was born: a `news.event` row
--     with `provenance = 'catalog'`, whether or not a story attached to it later. Its
--     `occurred_at` is the `changed_at` of the change it cards (the latest one, when a card
--     groups several), and its `created_at` is when a sweep pass carded it.
--   * A **windowed** event is one carded by a phase that reads its backlog through the window:
--     status, credits, release dates, studios and franchises (`pipeline_run.py`, the six
--     callers of `sweep_event_lookback_days`). `now_available` and `trailer` are
--     catalog-sourced too, but their phases do not read the window, so sections C and D leave
--     them out.
--   * The **window an event needed** is how far back its pass had to read to reach it: the
--     pass's `now` is the sweep run's `started_at`, and a change is read when
--     `changed_at >= now - window`. Section C counts it in whole days, rounded up, which is the
--     smallest SWEEP_EVENT_LOOKBACK_DAYS that would still have carded the event.
--   * A **feed day** is the UTC date of `created_at` (`public.service._publication_day`,
--     ADR-0016). Section F counts a day's two sections as the API ships them and as the page
--     lays them out: In the news by film, Not yet reported by **update type** and then film
--     (CONTEXT.md), so a film with changes of two update types is two rows there.
--
-- To re-run on a later snapshot, move :as_of (exclusive: the day after the last run).

\set as_of '2026-11-14'
\set first_day '2026-08-11'
-- The first feed day on which every credit attachment was carded out of the quarantine
-- (NEU-1368). Before it the hold was off or partly on, so the window was not yet its queue.
\set hold_live '2026-09-24'
\pset footer off
set timezone = 'UTC';

-- Every catalog-sourced event, with the sweep pass that carded it and the window that pass needed.
create temp table carded as
select e.id, e.film_id, e.event_type, e.status, e.occurred_at, e.created_at,
       e.created_at::date as feed_day,
       e.event_type not in ('now_available', 'trailer') as windowed,
       case
           when e.event_type in ('production_start', 'production_wrap', 'canceled') then 'status'
           when e.event_type = 'release_date' then 'release date'
           when e.event_type in ('casting', 'crew_attached') then 'credit attached'
           when e.event_type in ('cast_removed', 'crew_removed') then 'credit removed'
           when e.event_type in ('company_attached', 'company_removed') then 'studio'
           when e.event_type in ('collection_attached', 'collection_removed') then 'franchise'
           else 'not windowed'
       end as family,
       r.started_at as pass_started_at,
       ceil(extract(epoch from r.started_at - e.occurred_at) / 86400.0)::int as window_needed
from news.event e
left join lateral (
    select r.started_at
    from ingest.ingest_run r
    where r.kind = 'sweep' and r.started_at <= e.created_at
    order by r.started_at desc
    limit 1
) r on true
where e.provenance = 'catalog' and e.created_at < :'as_of';
create index on carded (feed_day);

-- ---------------------------------------------------------------------------------------------
-- A. The record: catalog-sourced events per feed day
-- ---------------------------------------------------------------------------------------------

\echo
\echo A1. Catalog-sourced events carded per feed day, by month
with days as (
    select d::date as feed_day from generate_series(:'first_day'::date, :'as_of'::date - 1, '1 day') d
), per_day as (
    select d.feed_day, count(c.id) as n
    from days d left join carded c using (feed_day)
    group by 1
)
select to_char(feed_day, 'YYYY-MM') as month, count(*) as days, sum(n) as events,
       percentile_cont(0.5) within group (order by n) as median_day,
       percentile_cont(0.9) within group (order by n) as p90_day,
       max(n) as tallest_day
from per_day group by rollup (1) order by 1;

\echo
\echo A2. The ten tallest feed days, and what was in them
select feed_day, count(*) as events,
       string_agg(distinct family || ' ' || per_family, ', ' order by family || ' ' || per_family) as mix
from (select c.*, count(*) over (partition by feed_day, family) as per_family from carded c) x
group by 1 order by 2 desc, 1 limit 10;

\echo
\echo A3. The first day each event type was carded, against an ordinary day for that type
with typed as (
    select event_type, feed_day, count(*) as n,
           min(feed_day) over (partition by event_type) as first_day
    from carded group by 1, 2
)
select event_type, first_day,
       max(n) filter (where feed_day = first_day) as carded_first_day,
       percentile_cont(0.5) within group (order by n) filter (where feed_day > first_day) as median_day_after,
       max(n) filter (where feed_day > first_day) as tallest_day_after
from typed group by 1, 2 order by 2, 1;

\echo
\echo A4. Credit removals carded on their first day, by whether the window could have reached them
select event_type, count(*) as carded_first_day,
       count(*) filter (where window_needed > 7) as older_than_the_window
from carded
where event_type in ('cast_removed', 'crew_removed')
  and feed_day = (select min(feed_day) from carded where event_type = 'cast_removed')
group by 1 order by 1;

-- ---------------------------------------------------------------------------------------------
-- B. Tranche flips: does admitting films card anything?
-- ---------------------------------------------------------------------------------------------

\echo
\echo B1. Films admitted per day in the two weeks the tranches opened, and the catalog-sourced events on them
with admitted as (
    select id, created_at, created_at::date as day
    from catalog.film
    where created_at >= :'first_day'::date and created_at < :'first_day'::date + 14
)
select a.day, count(distinct a.id) as films_admitted,
       count(c.id) filter (where c.created_at < a.day + 1) as events_that_day,
       count(c.id) filter (where c.created_at < a.day + 2) as events_by_next_day,
       count(c.id) filter (where c.created_at < a.day + 7) as events_within_a_week,
       (select count(*) from carded t where t.feed_day = a.day) as all_catalog_events_that_day
from admitted a left join carded c on c.film_id = a.id
group by 1 order by 1;

\echo
\echo B2. Catalog size against catalog-sourced events carded, by week
select date_trunc('week', d)::date as week,
       (select count(*) from catalog.film f where f.created_at < date_trunc('week', d) + interval '7 days') as films_at_week_end,
       (select count(*) from carded c where c.created_at >= date_trunc('week', d)
            and c.created_at < date_trunc('week', d) + interval '7 days') as catalog_events
from generate_series(:'first_day'::date, :'as_of'::date - 1, '7 days') d order by 1;

\echo
\echo B3. Catalog size before the first sweep and a week later
select (select count(*) from catalog.film where created_at < :'first_day'::date) as films_before,
       (select count(*) from catalog.film where created_at < :'first_day'::date + 7) as films_a_week_later;

\echo
\echo B4. What each sweep of that week says it admitted, and whether a tranche was still closed
-- `no_tranche` is the skip reason for a candidate whose seed grade is not yet admitted. The
-- first run summary without it is the first sweep with all three tranches open.
select started_at::date as day,
       substring(detail from '(\d+) admitted')::int as admitted_by_the_sweep,
       substring(detail from 'no_tranche=(\d+)')::int as skipped_no_tranche
from ingest.ingest_run
where kind = 'sweep' and status = 'succeeded'
  and started_at >= :'first_day'::date and started_at < :'first_day'::date + 7
order by 1;

-- ---------------------------------------------------------------------------------------------
-- C. How much of the window a pass uses
-- ---------------------------------------------------------------------------------------------

\echo
\echo C1. Windowed events by the window their pass needed, in days
select family,
       count(*) as events,
       count(*) filter (where window_needed <= 1) as "1",
       count(*) filter (where window_needed = 2) as "2",
       count(*) filter (where window_needed = 3) as "3",
       count(*) filter (where window_needed = 4) as "4",
       count(*) filter (where window_needed = 5) as "5",
       count(*) filter (where window_needed = 6) as "6",
       count(*) filter (where window_needed = 7) as "7",
       count(*) filter (where window_needed > 7) as "over 7"
from carded where windowed group by rollup (1) order by 1;

\echo
\echo C1b. The same, for feed days since the quarantine has held every attachment
select family,
       count(*) as events,
       count(*) filter (where window_needed <= 1) as "1",
       count(*) filter (where window_needed = 2) as "2",
       count(*) filter (where window_needed = 3) as "3",
       count(*) filter (where window_needed = 4) as "4",
       count(*) filter (where window_needed = 5) as "5",
       count(*) filter (where window_needed = 6) as "6",
       count(*) filter (where window_needed = 7) as "7",
       count(*) filter (where window_needed > 7) as "over 7"
from carded where windowed and feed_day >= :'hold_live' group by rollup (1) order by 1;

\echo
\echo C2. What each window would have carded of the same events
select w as window_days,
       count(*) filter (where window_needed <= w) as carded,
       count(*) filter (where window_needed > w) as lost,
       round(100.0 * count(*) filter (where window_needed > w) / count(*), 1) as lost_pct
from carded cross join generate_series(1, 10) w
where windowed and window_needed <= 7
group by 1 order by 1;

\echo
\echo C2b. The same replay, for feed days since the quarantine has held every attachment
select w as window_days,
       count(*) filter (where window_needed <= w) as carded,
       count(*) filter (where window_needed > w) as lost,
       round(100.0 * count(*) filter (where window_needed > w) / count(*), 1) as lost_pct
from carded cross join generate_series(3, 7) w
where windowed and window_needed <= 7 and feed_day >= :'hold_live'
group by 1 order by 1;

\echo
\echo C3. The events since then that needed more than four days, by type
-- `first_pass` marks an event carded on the first feed day its type was ever carded: backlog a
-- new carder read out of existing history, which is what a shorter window is meant to drop.
select event_type, window_needed,
       count(*) as events,
       count(*) filter (
           where feed_day = (select min(t.feed_day) from carded t where t.event_type = carded.event_type)
       ) as first_pass
from carded
where windowed and feed_day >= :'hold_live' and window_needed > 4
group by 1, 2 order by 2, 1;

\echo
\echo C4. Sanity holds that aged out of the window unread (ingest.credit_hold)
select reason, coalesce(release_reason, 'open') as outcome, count(*)
from ingest.credit_hold group by 1, 2 order by 1, 2;

-- ---------------------------------------------------------------------------------------------
-- D. The first pass: what a window of W days hands a pass that has carded nothing yet
-- ---------------------------------------------------------------------------------------------

\echo
\echo D1. 2026-08-11 reconstructed: status events a first pass reading W days back would card
-- `STATUS_EVENT_TYPES` carded In Production and Post Production on that day (Canceled joined on
-- 2026-09-24), and `ONCE_PER_FILM_EVENT_TYPES` cards each at most once per film, hence the
-- distinct count. The pass also cards what its own refresh phase wrote, so the upper bound is
-- the end of the pass and `own_pass` is the part no window could remove.
with first_pass as (
    select started_at, finished_at from ingest.ingest_run
    where kind = 'sweep' and status = 'succeeded' order by started_at limit 1
), history as (
    select min(changed_at) as began from catalog.film_field_change
)
select w as window_days,
       count(distinct (c.film_id, c.new_value)) as status_events,
       count(distinct (c.film_id, c.new_value)) filter (where c.changed_at >= p.started_at) as own_pass,
       (select round(extract(epoch from started_at - began) / 86400.0) from first_pass, history) as days_of_history
from first_pass p
cross join (values (1), (3), (5), (7), (14), (21), (30), (37)) v (w)
left join catalog.film_field_change c
    on c.field = 'status'
   and c.new_value in ('"In Production"', '"Post Production"')
   and c.changed_at >= p.started_at - make_interval(days => w)
   and c.changed_at <= p.finished_at
group by 1 order by 1;

\echo
\echo D2. W days of changes in one pass: windowed events by the day of their change, since the hold
-- What a pass would card with W days to catch up on: a carder reading history that predates it,
-- or the first pass after carding stopped for W days. The last seven days of the snapshot are
-- left out, because changes that recent are still in the hold and have no event yet.
with per_day as (
    select d::date as day,
           (select count(*) from carded c where c.windowed and c.occurred_at::date = d::date) as n
    from generate_series(:'hold_live'::date, :'as_of'::date - 8, '1 day') d
)
select w as window_days,
       percentile_cont(0.5) within group (order by total) as median_total,
       max(total) as largest_total
from (values (1), (3), (5), (7), (10), (14)) v (w)
cross join lateral (
    select day, sum(n) over (order by day rows between (w - 1) preceding and current row) as total,
           row_number() over (order by day) as day_index
    from per_day
) t
where day_index >= w
group by 1 order by 1;

\echo
\echo D3. What a new carder would find: film_field_change rows per tracked field
select field, count(*) as changes,
       (select max(changed_at)::date - min(changed_at)::date + 1 from catalog.film_field_change) as days_of_history,
       round(7.0 * count(*) / (select max(changed_at)::date - min(changed_at)::date + 1
                               from catalog.film_field_change)) as in_a_7_day_window
from catalog.film_field_change
where changed_at < :'as_of'
group by 1 order by 2 desc;

-- ---------------------------------------------------------------------------------------------
-- E. Outages: the other thing the window is for
-- ---------------------------------------------------------------------------------------------

\echo
\echo E1. Sweep runs by outcome
select status, count(*) as runs, min(started_at)::date as first, max(started_at)::date as last
from ingest.ingest_run
where kind = 'sweep' and started_at < :'as_of' group by 1 order by 1;

\echo
\echo E2. Days with no successful sweep, and the longest gap between two successful starts
select count(*) as days_without_a_successful_sweep
from generate_series(:'first_day'::date, :'as_of'::date - 1, '1 day') d
where not exists (
    select 1 from ingest.ingest_run r
    where r.kind = 'sweep' and r.status = 'succeeded' and r.started_at::date = d::date
);
select max(gap) as longest_gap
from (
    select started_at - lag(started_at) over (order by started_at) as gap
    from ingest.ingest_run where kind = 'sweep' and status = 'succeeded'
) g;

-- ---------------------------------------------------------------------------------------------
-- F. The feed: rows per section per feed day
-- ---------------------------------------------------------------------------------------------

-- `feed_visible()`: a film with a slug, a type that is not hidden, a release-date region the
-- film's readers are in, and a summary row. Story-born events are in here too. `update_type`
-- is the heading a Not yet reported event is filed under (CONTEXT.md, **Update type**).
create temp table feed_event as
select e.created_at::date as feed_day, e.film_id,
       exists (select 1 from news.event_story es where es.event_id = e.id) as news_backed,
       case
           when e.event_type = 'now_available' then 'Now available'
           when e.event_type = 'trailer' then 'Trailer'
           when e.event_type = 'release_date' then 'Release date'
           when e.event_type in ('production_start', 'production_wrap', 'canceled') then 'Production status'
           when e.event_type in ('casting', 'cast_removed') then 'Cast'
           when e.event_type in ('crew_attached', 'crew_removed') then 'Crew'
           when e.event_type in ('company_attached', 'company_removed') then 'Studios'
           when e.event_type in ('collection_attached', 'collection_removed') then 'Franchise'
           else 'Other updates'
       end as update_type
from news.event e
join news.event_summary s on s.event_id = e.id
join catalog.film f on f.id = e.film_id
where f.slug is not null
  and e.event_type <> 'other'
  and (e.event_type <> 'release_date' or e.region is null or e.region = 'US'
       or e.region = any (f.origin_country))
  and e.created_at >= :'first_day' and e.created_at < :'as_of';

create temp table feed_day as
select d::date as feed_day,
       count(distinct e.film_id) filter (where e.news_backed) as news_rows,
       count(distinct e.film_id) filter (where not e.news_backed) as tmdb_films,
       count(distinct (e.update_type, e.film_id)) filter (where not e.news_backed) as tmdb_rows,
       count(*) filter (where not e.news_backed) as tmdb_events
from generate_series(:'first_day'::date, :'as_of'::date - 1, '1 day') d
left join feed_event e on e.feed_day = d::date
group by 1;

\echo
\echo F1. Rows per feed day in each section, by month
select to_char(feed_day, 'YYYY-MM') as month, count(*) as days,
       percentile_cont(0.5) within group (order by news_rows) as news_median,
       max(news_rows) as news_tallest,
       percentile_cont(0.5) within group (order by tmdb_films) as tmdb_films_median,
       percentile_cont(0.5) within group (order by tmdb_rows) as tmdb_median,
       percentile_cont(0.9) within group (order by tmdb_rows) as tmdb_p90,
       max(tmdb_rows) as tmdb_tallest,
       count(*) filter (where tmdb_rows > news_rows) as days_tmdb_taller
from feed_day group by rollup (1) order by 1;

\echo
\echo F2. The same, before and since the first studio cards on 2026-09-28
select feed_day >= '2026-09-28' as since_studios, count(*) as days,
       percentile_cont(0.5) within group (order by news_rows) as news_median,
       percentile_cont(0.5) within group (order by tmdb_rows) as tmdb_median,
       percentile_cont(0.9) within group (order by tmdb_rows) as tmdb_p90,
       max(tmdb_rows) as tmdb_tallest,
       percentile_cont(0.5) within group (order by tmdb_events) as tmdb_events_median
from feed_day group by 1 order by 1;

\echo
\echo F3. The ten tallest Not yet reported sections
select feed_day, tmdb_rows, tmdb_films, tmdb_events, news_rows
from feed_day order by tmdb_rows desc, feed_day limit 10;

\echo
\echo F4. Not yet reported rows per feed day by update type, since 2026-09-28
select update_type,
       round(count(distinct (feed_day, film_id))::numeric
             / (select count(*) from feed_day where feed_day >= '2026-09-28'), 1) as rows_a_day
from feed_event
where not news_backed and feed_day >= '2026-09-28'
group by 1 order by 2 desc;
