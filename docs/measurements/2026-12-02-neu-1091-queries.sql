-- NEU-1091 — post-expansion re-measurement against the NEU-970 baseline.
--
-- Read-only. Every number in 2026-12-02-neu-1091-post-expansion-remeasurement.md comes from
-- this file, run against a prod-refreshed local database:
--
--   docker exec -i tbc_postgresql_db psql -U root -d upmovies \
--     < docs/measurements/2026-12-02-neu-1091-queries.sql
--
-- Three definitions carry the comparison, and section A proves them by reproducing the
-- recorded baseline (ADR-0004) before section B applies them to the post-expansion window:
--
--   * A story's day is `published_at::date` (UTC). "Linked" is `film_id IS NOT NULL`.
--   * "Production trade" is every curated feed except ScreenRant (and never Google News).
--   * The baseline is the corpus as it stood on 2026-08-05: stories fetched, links made and
--     events created before 2026-08-06. Later runs attached new stories to old events, so
--     the as-of bound is what makes the old numbers reproducible.
--
-- "Production trade" is ADR-0004's phrase and not a glossary term: it is the trade feeds minus
-- ScreenRant. To re-run on a later snapshot, move :post_end (exclusive) and nothing else.

\set base_start '2026-06-27'
\set base_end   '2026-08-06'
\set post_start '2026-08-15'
\set post_end   '2026-11-14'
\pset footer off

-- Admission paths. A film is sweep-admitted when it entered the catalog after the first tranche
-- opened (2026-08-11) and carried no release date when it did: either it is undated now and
-- never had a release_date change, or its first recorded release_date change is from NULL.
create temp view film_admission as
select
    f.id,
    f.created_at,
    f.release_date,
    case
        when f.created_at < '2026-08-11' then 'before the first tranche'
        when coalesce(
            (
                select c.old_value is null or c.old_value = 'null'::jsonb
                from catalog.film_field_change c
                where c.film_id = f.id and c.field = 'release_date'
                order by c.changed_at, c.id
                limit 1
            ),
            f.release_date is null
        ) then 'sweep (undated at admission)'
        else 'discover (dated at admission)'
    end as admission_path
from catalog.film f;

create temp view trade_story as
select s.* from news.story s
where s.source not like 'Google News%' and s.source <> 'ScreenRant';

\echo
\echo == A. Baseline reproduction (corpus as of 2026-08-05) ==
\echo
\echo A1. Production-trade stories linked, baseline window (recorded: ~41/week)
select
    count(*) as linked,
    round(count(*) / 6.0, 1) as per_week_over_6,
    round(count(*) / ((:'base_end'::date - :'base_start'::date) / 7.0), 1) as per_week_over_40_days
from trade_story
where film_id is not null and linked_at < :'base_end'
  and published_at >= :'base_start' and published_at < :'base_end';

\echo A1b. Production-trade no-match stories, baseline window (recorded: ~71/week = 20% of these)
select
    count(*) as no_match,
    round(count(*) / 6.0, 1) as per_week_over_6,
    round(0.2 * count(*) / 6.0, 1) as twenty_pct_per_week
from trade_story
where link_note like 'no-match%'
  and published_at >= :'base_start' and published_at < :'base_end';

\echo A2. (film, day) pairs carrying exactly one linked story (recorded: 67.7%)
with pairs as (
    select film_id, published_at::date as day, count(*) as n
    from news.story
    where film_id is not null and linked_at < :'base_end'
    group by 1, 2
)
select count(*) as pairs, count(*) filter (where n = 1) as singles,
       round(100.0 * count(*) filter (where n = 1) / count(*), 1) as pct_single
from pairs;

\echo A3. Events spanning zero days between first and last story (recorded: 164 of 199)
with span as (
    select e.id, min(s.published_at)::date as first_day, max(s.published_at)::date as last_day
    from news.event e
    join news.event_story es on es.event_id = e.id
    join news.story s on s.id = es.story_id
    where e.created_at < :'base_end' and s.fetched_at < :'base_end'
    group by 1
)
select count(*) as events, count(*) filter (where first_day = last_day) as zero_day
from span;

\echo A4. Split-beat candidates: same film, same type, <=14 days apart (recorded: 227 pairs, 223 other)
select count(*) as pairs,
       count(*) filter (where a.event_type = 'other') as hidden_other,
       count(*) filter (where a.event_type <> 'other') as visible
from news.event a
join news.event b
  on a.film_id = b.film_id and a.event_type = b.event_type and a.id < b.id
 and abs(extract(epoch from a.occurred_at - b.occurred_at)) <= 14 * 86400
where a.created_at < :'base_end' and b.created_at < :'base_end';

\echo A5. Event type mix, baseline
select event_type, count(*) as events,
       round(100.0 * count(*) / sum(count(*)) over (), 1) as pct
from news.event where created_at < :'base_end'
group by 1 order by 2 desc;

\echo
\echo == B. Post-expansion window ==
\echo
\echo B1. Production-trade stories linked per week (the headline)
select
    count(*) as linked,
    count(distinct film_id) as films,
    round((:'post_end'::date - :'post_start'::date) / 7.0, 1) as weeks,
    round(count(*) / ((:'post_end'::date - :'post_start'::date) / 7.0), 1) as per_week
from trade_story
where film_id is not null
  and published_at >= :'post_start' and published_at < :'post_end';

\echo B1b. ... by the admission path of the film linked to
select c.admission_path, count(*) as linked,
       round(count(*) / ((:'post_end'::date - :'post_start'::date) / 7.0), 1) as per_week
from trade_story s join film_admission c on c.id = s.film_id
where s.published_at >= :'post_start' and s.published_at < :'post_end'
group by 1 order by 2 desc;

\echo B1c. ... by whether the film was undated on the day the story ran
select
    case when c.release_date is null then 'undated now'
         when exists (
             select 1 from catalog.film_field_change ch
             where ch.film_id = c.id and ch.field = 'release_date'
               and (ch.old_value is null or ch.old_value = 'null'::jsonb)
               and ch.changed_at > s.published_at
         ) then 'undated when the story ran, dated since'
         else 'dated when the story ran' end as film_state,
    count(*) as linked,
    round(count(*) / ((:'post_end'::date - :'post_start'::date) / 7.0), 1) as per_week
from trade_story s join film_admission c on c.id = s.film_id
where s.published_at >= :'post_start' and s.published_at < :'post_end'
group by 1 order by 2 desc;

\echo B1d. ... week by week, from the start of the corpus
select date_trunc('week', published_at)::date as week_of,
       count(*) filter (where film_id is not null) as linked,
       count(*) filter (where link_note like 'no-match%') as no_match,
       count(*) as fetched
from trade_story
where published_at >= '2026-06-29' and published_at < :'post_end'
group by 1 order by 1;

\echo B1e. ... by outlet, per week of the actual window (40 days, 91 days), baseline (as-of) against post
select s.source,
       round(count(*) filter (where s.film_id is not null and s.linked_at < :'base_end'
                                and s.published_at >= :'base_start' and s.published_at < :'base_end')
             / ((:'base_end'::date - :'base_start'::date) / 7.0), 1) as base_per_week,
       round(count(*) filter (where s.film_id is not null
                                and s.published_at >= :'post_start' and s.published_at < :'post_end')
             / ((:'post_end'::date - :'post_start'::date) / 7.0), 1) as post_per_week
from trade_story s group by 1 order by 3 desc;

\echo B1f. Production-trade no-match stories per week, post window
select count(*) as no_match,
       round(count(*) / ((:'post_end'::date - :'post_start'::date) / 7.0), 1) as per_week
from trade_story
where link_note like 'no-match%'
  and published_at >= :'post_start' and published_at < :'post_end';

\echo B2. (film, day) pairs carrying exactly one linked story, post window
with pairs as (
    select film_id, published_at::date as day, count(*) as n
    from news.story
    where film_id is not null
      and published_at >= :'post_start' and published_at < :'post_end'
    group by 1, 2
)
select count(*) as pairs, count(*) filter (where n = 1) as singles,
       round(100.0 * count(*) filter (where n = 1) / count(*), 1) as pct_single,
       count(*) filter (where n = 2) as two, count(*) filter (where n between 3 and 4) as three_four,
       count(*) filter (where n >= 5) as five_plus, max(n) as max_n
from pairs;

\echo B3. Story-sourced events created in the post window: span between first and last story
with span as (
    select e.id, e.event_type,
           min(s.published_at)::date as first_day, max(s.published_at)::date as last_day,
           count(*) as stories
    from news.event e
    join news.event_story es on es.event_id = e.id
    join news.story s on s.id = es.story_id
    where e.provenance = 'story'
      and e.created_at >= :'post_start' and e.created_at < :'post_end'
    group by 1, 2
)
select count(*) as events, count(*) filter (where first_day = last_day) as zero_day,
       round(100.0 * count(*) filter (where first_day = last_day) / count(*), 1) as pct_zero_day,
       count(*) filter (where stories = 1) as single_story,
       count(*) filter (where last_day - first_day between 1 and 3) as span_1_3,
       count(*) filter (where last_day - first_day > 3) as span_over_3
from span;

\echo B4. Split-beat candidates among story-sourced events created in the post window
select a.event_type, count(*) as pairs
from news.event a
join news.event b
  on a.film_id = b.film_id and a.event_type = b.event_type and a.id < b.id
 and abs(extract(epoch from a.occurred_at - b.occurred_at)) <= 14 * 86400
where a.provenance = 'story' and b.provenance = 'story'
  and a.status = 'published' and b.status = 'published'
  and a.created_at >= :'post_start' and a.created_at < :'post_end'
  and b.created_at >= :'post_start' and b.created_at < :'post_end'
group by 1 order by 2 desc;

\echo B5. Story-sourced event type mix: baseline against post window (share of visible types)
with mix as (
    select event_type,
           count(*) filter (where created_at < :'base_end') as base_n,
           count(*) filter (where created_at >= :'post_start' and created_at < :'post_end') as post_n
    from news.event where provenance = 'story'
    group by 1
)
select event_type, base_n,
       case when event_type <> 'other' then
           round(100.0 * base_n / sum(base_n) filter (where event_type <> 'other') over (), 1)
       end as base_pct_of_visible,
       post_n,
       case when event_type <> 'other' then
           round(100.0 * post_n / sum(post_n) filter (where event_type <> 'other') over (), 1)
       end as post_pct_of_visible
from mix order by post_n desc;

\echo B5b. Multi-story share by type, post window (where attach quality matters)
select e.event_type, count(*) as events,
       count(*) filter (where n > 1) as multi_story,
       round(100.0 * count(*) filter (where n > 1) / count(*), 1) as pct_multi,
       count(*) filter (where outlets > 1) as multi_outlet
from news.event e
join lateral (
    select count(*) as n, count(distinct s.source) as outlets
    from news.event_story es join news.story s on s.id = es.story_id
    where es.event_id = e.id
) m on true
where e.provenance = 'story' and e.event_type <> 'other'
  and e.created_at >= :'post_start' and e.created_at < :'post_end'
group by 1 order by 2 desc;

\echo B6. Catalog-sourced against story-sourced events, post window (visible, published)
select provenance, count(*) as events,
       round(100.0 * count(*) / sum(count(*)) over (), 1) as pct
from news.event
where status = 'published' and event_type <> 'other'
  and occurred_at >= :'post_start' and occurred_at < :'post_end'
group by 1 order by 2 desc;

\echo B6b. ... by type
select event_type,
       count(*) filter (where provenance = 'catalog') as catalog,
       count(*) filter (where provenance = 'story') as story
from news.event
where status = 'published' and event_type <> 'other'
  and occurred_at >= :'post_start' and occurred_at < :'post_end'
group by 1 order by 2 desc, 3 desc;

\echo B7. Catalog size by admission path, and how many films ever received a linked story or an event
select c.admission_path, count(*) as films,
       count(*) filter (where c.release_date is null) as undated_now,
       count(*) filter (where exists (select 1 from news.story s where s.film_id = c.id)) as with_story,
       round(100.0 * count(*) filter (where exists (select 1 from news.story s where s.film_id = c.id))
             / count(*), 1) as pct_with_story,
       count(*) filter (where exists (
           select 1 from news.event e
           where e.film_id = c.id and e.provenance = 'story' and e.event_type <> 'other'
             and e.status = 'published')) as with_visible_story_event,
       count(*) filter (where exists (
           select 1 from news.event e
           where e.film_id = c.id and e.event_type <> 'other' and e.status = 'published'))
           as with_any_visible_event
from film_admission c
where c.created_at < :'post_end'
group by 1 order by 2 desc;

\echo B8. Quiescence of sweep-admitted films still undated (dormancy is derived; prod N = 365)
with q as (
    select c.id,
           greatest(
               c.created_at,
               coalesce((select max(ch.changed_at) from catalog.film_field_change ch
                         where ch.film_id = c.id), c.created_at),
               coalesce((select max(s.linked_at) from news.story s where s.film_id = c.id),
                        c.created_at)
           ) as last_signal,
           exists (select 1 from catalog.film_field_change ch where ch.film_id = c.id) as ever_changed,
           exists (select 1 from news.story s where s.film_id = c.id) as ever_linked
    from film_admission c
    where c.admission_path = 'sweep (undated at admission)' and c.release_date is null
      and c.created_at < :'post_end'
)
select count(*) as undated_sweep_films,
       count(*) filter (where not ever_changed and not ever_linked) as no_signal_since_admission,
       count(*) filter (where :'post_end'::timestamptz - last_signal >= interval '30 days') as quiet_30d,
       count(*) filter (where :'post_end'::timestamptz - last_signal >= interval '60 days') as quiet_60d,
       count(*) filter (where :'post_end'::timestamptz - last_signal >= interval '90 days') as quiet_90d,
       count(*) filter (where :'post_end'::timestamptz - last_signal >= interval '365 days') as dormant_at_365
from q;

\echo B9. Retrieval health over the post window (the §7.2 guard)
select count(*) as link_runs,
       sum(h.stories_retrieved) as stories_retrieved,
       round(100.0 * sum(h.saturated_stories) / nullif(sum(h.stories_retrieved), 0), 2)
           as saturation_pct,
       round(max(100.0 * h.saturated_stories / nullif(h.stories_retrieved, 0)), 2)
           as worst_run_saturation_pct,
       round(100.0 * sum(h.zero_candidate_stories) / nullif(sum(h.stories_retrieved), 0), 2)
           as zero_candidate_pct,
       count(*) filter (where h.soft_breach) as soft_breaches
from ingest.run_retrieval_health h
join ingest.ingest_run r on r.id = h.run_id
where r.started_at >= :'post_start' and r.started_at < :'post_end';

\echo B9b. ... week by week, from before the first tranche
select date_trunc('week', r.started_at)::date as week_of, count(*) as link_runs,
       sum(h.stories_retrieved) as stories,
       round(100.0 * sum(h.saturated_stories) / nullif(sum(h.stories_retrieved), 0), 1) as saturation_pct,
       round(avg(h.mean_candidates)::numeric, 1) as mean_candidates,
       count(*) filter (where h.soft_breach) as soft_breaches
from ingest.run_retrieval_health h
join ingest.ingest_run r on r.id = h.run_id
where r.started_at < :'post_end'
group by 1 order by 1;

\echo B10. Link rate: production-trade stories linked / fetched
select
    round(100.0 * count(*) filter (where film_id is not null and linked_at < :'base_end'
                                     and published_at >= :'base_start' and published_at < :'base_end')
          / count(*) filter (where fetched_at < :'base_end'
                               and published_at >= :'base_start' and published_at < :'base_end'), 1)
        as base_link_rate_pct,
    round(100.0 * count(*) filter (where film_id is not null
                                     and published_at >= :'post_start' and published_at < :'post_end')
          / count(*) filter (where published_at >= :'post_start' and published_at < :'post_end'), 1)
        as post_link_rate_pct
from trade_story;

\echo B11. First story per production-trade feed (the baseline feed set was still filling in)
select source, min(published_at)::date as first_story,
       count(*) filter (where published_at >= :'base_start' and published_at < '2026-07-13') as stories_before_jul_13
from trade_story group by 1 order by 2;

\echo B12. Baseline restricted to the weeks every feed was live (2026-07-13 onward), as of 2026-08-05
select count(*) as linked,
       round(count(*) / ((:'base_end'::date - '2026-07-13'::date) / 7.0), 1) as per_week
from trade_story
where film_id is not null and linked_at < :'base_end'
  and published_at >= '2026-07-13' and published_at < :'base_end';

\echo B12b. The baseline was rising: per week by feed group, before and after 2026-07-13 (as of 2026-08-05)
select case when source in ('Deadline', 'Variety', 'The Hollywood Reporter')
            then 'the three feeds live from the start' else 'the four feeds that began 2026-07-14' end as feeds,
       round(count(*) filter (where published_at < '2026-07-13')
             / (('2026-07-13'::date - :'base_start'::date) / 7.0), 1) as before_jul_13_per_week,
       round(count(*) filter (where published_at >= '2026-07-13')
             / ((:'base_end'::date - '2026-07-13'::date) / 7.0), 1) as from_jul_13_per_week
from trade_story
where film_id is not null and linked_at < :'base_end'
  and published_at >= :'base_start' and published_at < :'base_end'
group by 1;

\echo B12c. Production-trade no-match per week over the same all-feeds weeks (20% of it is the rescuable estimate)
select count(*) as no_match,
       round(count(*) / ((:'base_end'::date - '2026-07-13'::date) / 7.0), 1) as per_week,
       round(0.2 * count(*) / ((:'base_end'::date - '2026-07-13'::date) / 7.0), 1) as twenty_pct_per_week
from trade_story
where link_note like 'no-match%'
  and published_at >= '2026-07-13' and published_at < :'base_end';

\echo B12d. Links to a film that was dated when the story ran, as a share of stories fetched
select
    round(100.0 * count(*) filter (where film_id is not null and linked_at < :'base_end'
                                     and published_at >= '2026-07-13' and published_at < :'base_end')
          / count(*) filter (where fetched_at < :'base_end'
                               and published_at >= '2026-07-13' and published_at < :'base_end'), 1)
        as base_all_feeds_weeks_pct,
    round(100.0 * count(*) filter (
              where film_id is not null
                and published_at >= :'post_start' and published_at < :'post_end'
                and exists (
                    select 1 from catalog.film f
                    where f.id = trade_story.film_id and f.release_date is not null
                      and not exists (
                          select 1 from catalog.film_field_change ch
                          where ch.film_id = f.id and ch.field = 'release_date'
                            and (ch.old_value is null or ch.old_value = 'null'::jsonb)
                            and ch.changed_at > trade_story.published_at)))
          / count(*) filter (where published_at >= :'post_start' and published_at < :'post_end'), 1)
        as post_pct
from trade_story;

\echo B13. Sweep-admitted, still-undated films admitted 90+ days before the snapshot: signals since admission
select count(*) as films,
       count(*) filter (where not exists (select 1 from catalog.film_field_change ch where ch.film_id = c.id)
                          and not exists (select 1 from news.story s where s.film_id = c.id))
           as no_change_and_no_story,
       count(*) filter (where exists (select 1 from news.story s where s.film_id = c.id)) as with_story,
       count(*) filter (where exists (select 1 from catalog.film_field_change ch where ch.film_id = c.id))
           as with_tmdb_change
from film_admission c
where c.admission_path = 'sweep (undated at admission)' and c.release_date is null
  and c.created_at < :'post_end'::timestamptz - interval '90 days';

\echo B14. The three clustering numbers over the last six weeks alone (a baseline-sized window)
with pairs as (
    select film_id, published_at::date as day, count(*) as n
    from news.story
    where film_id is not null
      and published_at >= :'post_end'::date - 42 and published_at < :'post_end'
    group by 1, 2
), span as (
    select e.id, min(s.published_at)::date as first_day, max(s.published_at)::date as last_day
    from news.event e
    join news.event_story es on es.event_id = e.id
    join news.story s on s.id = es.story_id
    where e.provenance = 'story'
      and e.created_at >= :'post_end'::date - 42 and e.created_at < :'post_end'
    group by 1
)
select (select count(*) from pairs) as film_days,
       (select round(100.0 * count(*) filter (where n = 1) / count(*), 1) from pairs) as pct_single,
       (select count(*) from span) as events,
       (select count(*) filter (where first_day = last_day) from span) as zero_day,
       (select round(count(*) / 6.0, 1) from trade_story
         where film_id is not null
           and published_at >= :'post_end'::date - 42 and published_at < :'post_end')
           as trade_linked_per_week;

\echo B15. Casting events (story-sourced, published) and how many hold more than one story
select
    count(*) filter (where e.created_at < :'base_end') as base_casting_events,
    count(*) filter (where e.created_at >= :'post_start' and e.created_at < :'post_end') as post_casting_events,
    count(*) filter (where e.created_at >= :'post_start' and e.created_at < :'post_end' and m.n > 1)
        as post_multi_story,
    count(*) filter (where e.created_at >= :'post_start' and e.created_at < :'post_end'
                       and m.last_day > m.first_day) as post_multi_day
from news.event e
join lateral (
    select count(*) as n, min(s.published_at)::date as first_day, max(s.published_at)::date as last_day
    from news.event_story es join news.story s on s.id = es.story_id
    where es.event_id = e.id
) m on true
where e.provenance = 'story' and e.event_type = 'casting' and e.status = 'published';

\echo B16. One beat split across two catalog films (same type, shared subject, within 3 days)
select fa.title as film_a, fa.tmdb_id as tmdb_a, fb.title as film_b, fb.tmdb_id as tmdb_b,
       a.event_type, a.occurred_at::date as day, a.subject_key,
       (select count(*) from news.event_story es where es.event_id = a.id) as stories_a,
       (select count(*) from news.event_story es where es.event_id = b.id) as stories_b
from news.event a
join news.event b
  on a.id < b.id and a.film_id <> b.film_id and a.event_type = b.event_type
 and a.subject_key && b.subject_key
 and abs(extract(epoch from a.occurred_at - b.occurred_at)) <= 3 * 86400
join catalog.film fa on fa.id = a.film_id
join catalog.film fb on fb.id = b.film_id
where a.provenance = 'story' and b.provenance = 'story'
  and a.status = 'published' and b.status = 'published'
  and a.created_at >= :'post_start' and b.created_at >= :'post_start'
order by 6;

\echo B17. Titles shared by two or more undated films admitted since the first tranche (folded title)
select count(*) as shared_titles, sum(n) as films
from (
    select title_fold, count(*) as n from catalog.film
    where release_date is null and created_at >= '2026-08-11' and created_at < :'post_end'
    group by 1 having count(*) > 1
) t;

\echo B18. Visible story-sourced events: the denominator for a defect rate
select
    (select count(*) from news.event
      where created_at < :'base_end' and event_type <> 'other') as base_visible_events,
    (select count(*) from news.event
      where provenance = 'story' and event_type <> 'other'
        and created_at >= :'post_start' and created_at < :'post_end') as post_visible_events;

\echo B19. Later-day stories in the over-merged casting events: how many headlines name a performer the event already held
with ev as (
    select e.id, e.subject_key, min(s.published_at)::date as first_day
    from news.event e
    join news.event_story es on es.event_id = e.id
    join news.story s on s.id = es.story_id
    join catalog.film f on f.id = e.film_id
    where e.provenance = 'story' and e.event_type = 'casting' and e.status = 'published'
      and e.created_at >= :'post_start' and e.created_at < :'post_end'
      -- the 27 events ...-casting-events.csv marks "over-merge: a later casting announcement"
      and f.title in (
          'Bad Influence', 'C.L.A.Y.', 'Compassionate Release', 'Copperhead', 'Deadlocked',
          'Egg Baby', 'Iron Jane', 'Lincoln in the Bardo', 'Lizard Music', 'Love Love', 'My Jesus',
          'Narcs', 'Naughty', 'Old Friends New Friends', 'One Night Out', 'Playmates', 'PREPPY',
          'Pumping Black', 'Scapegoat', 'Seasons', 'Supermax', 'Survive: The Game',
          'The Decline of F*cking Western Civilization', 'Throttled',
          'Untitled Fred Astaire Biopic', 'Upgraded 2')
    group by 1, 2
    having count(*) > 1
)
select count(*) as later_day_stories,
       count(*) filter (where exists (
           select 1 from unnest(ev.subject_key) k where lower(s.title) like '%' || k || '%'))
           as headline_names_a_recorded_performer
from ev
join news.event_story es on es.event_id = ev.id
join news.story s on s.id = es.story_id
where s.published_at::date > ev.first_day;

\echo B20. Visible non-casting story events spanning more than three days (read, not classified)
select count(*) as events
from (
    select e.id
    from news.event e
    join news.event_story es on es.event_id = e.id
    join news.story s on s.id = es.story_id
    where e.provenance = 'story' and e.status = 'published'
      and e.event_type not in ('other', 'casting')
      and e.created_at >= :'post_start' and e.created_at < :'post_end'
    group by 1
    having max(s.published_at)::date - min(s.published_at)::date > 3
) t;

-- == C. The rows that were read by hand ==
--
-- These print the candidates; the verdicts are in the three CSVs beside this file. Each
-- sample is ordered by md5(id), so it is the same 60 stories on any copy of the data.
--
--   C1  every visible split-beat candidate pair from B4       -> ...-split-beat-pairs.csv
--   C2  every multi-story casting event, post and baseline    -> ...-casting-events.csv
--   C3  60 linked production-trade stories, post and baseline -> ...-linked-sample.csv
--   C4  60 no-match production-trade stories, post            -> ...-no-match-sample.csv
--
-- They are long, so they are off unless asked for:  psql -v hand=1 ...
\if :{?hand}

\echo C1. Visible split-beat candidate pairs
select f.title as film, a.event_type, a.occurred_at::date as a_day, b.occurred_at::date as b_day,
       a.subject_key as a_subject, b.subject_key as b_subject,
       (select string_agg(left(s.title, 110), ' || ' order by s.published_at)
          from news.event_story es join news.story s on s.id = es.story_id
         where es.event_id = a.id) as a_headlines,
       (select string_agg(left(s.title, 110), ' || ' order by s.published_at)
          from news.event_story es join news.story s on s.id = es.story_id
         where es.event_id = b.id) as b_headlines
from news.event a
join news.event b
  on a.film_id = b.film_id and a.event_type = b.event_type and a.id < b.id
 and abs(extract(epoch from a.occurred_at - b.occurred_at)) <= 14 * 86400
join catalog.film f on f.id = a.film_id
where a.provenance = 'story' and b.provenance = 'story'
  and a.status = 'published' and b.status = 'published' and a.event_type <> 'other'
  and a.created_at >= :'post_start' and a.created_at < :'post_end'
  and b.created_at >= :'post_start' and b.created_at < :'post_end'
order by f.title, a.occurred_at;

\echo C2. Multi-story casting events, post window
select f.title as film, e.subject_key,
       max(s.published_at)::date - min(s.published_at)::date as span_days,
       string_agg(s.published_at::date || ' ' || s.source || ': ' || left(s.title, 110), E'\n'
                  order by s.published_at) as headlines
from news.event e
join catalog.film f on f.id = e.film_id
join news.event_story es on es.event_id = e.id
join news.story s on s.id = es.story_id
where e.provenance = 'story' and e.event_type = 'casting' and e.status = 'published'
  and e.created_at >= :'post_start' and e.created_at < :'post_end'
group by e.id, f.title, e.subject_key
having count(*) > 1
order by 3 desc, 1;

\echo C2b. Multi-story casting events, baseline (as of 2026-08-05)
select f.title as film, e.subject_key,
       max(s.published_at)::date - min(s.published_at)::date as span_days,
       string_agg(s.published_at::date || ' ' || s.source || ': ' || left(s.title, 110), E'\n'
                  order by s.published_at) as headlines
from news.event e
join catalog.film f on f.id = e.film_id
join news.event_story es on es.event_id = e.id
join news.story s on s.id = es.story_id
where e.event_type = 'casting' and e.created_at < :'base_end' and s.fetched_at < :'base_end'
group by e.id, f.title, e.subject_key
having count(*) > 1
order by 3 desc, 1;

\echo C3. Linked production-trade stories, sample of 60
select row_number() over (order by md5(s.id::text)) as n, s.published_at::date as day, s.source,
       s.title, f.title as linked_film, f.release_date, f.status
from trade_story s join catalog.film f on f.id = s.film_id
where s.published_at >= :'post_start' and s.published_at < :'post_end'
order by md5(s.id::text) limit 60;

\echo C3b. Linked production-trade stories, baseline (as of 2026-08-05), sample of 60
select row_number() over (order by md5(s.id::text)) as n, s.published_at::date as day, s.source,
       s.title, f.title as linked_film, f.release_date
from trade_story s join catalog.film f on f.id = s.film_id
where s.linked_at < :'base_end'
  and s.published_at >= :'base_start' and s.published_at < :'base_end'
order by md5(s.id::text) limit 60;

\echo C4. No-match production-trade stories, sample of 60
select row_number() over (order by md5(s.id::text)) as n, s.published_at::date as day, s.source, s.title
from trade_story s
where s.link_note like 'no-match%'
  and s.published_at >= :'post_start' and s.published_at < :'post_end'
order by md5(s.id::text) limit 60;

\endif
