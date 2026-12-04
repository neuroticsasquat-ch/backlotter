-- NEU-2741 — why later signings attach to a film's earlier casting event.
--
-- Read-only. Every count in 2026-12-03-neu-2741-casting-over-merge-cause.md comes from this
-- file, run against the same prod-refreshed local database NEU-1091 measured (last run
-- 2026-11-13 23:00 UTC):
--
--   docker exec -i tbc_postgresql_db psql -U root -d upmovies \
--     < docs/measurements/2026-12-03-neu-2741-queries.sql
--
-- `ingest.llm_call` stores tokens, latency and cost, and neither the prompt nor the reply, so
-- what the cluster stage was shown is rebuilt here from the tables `build_cluster_request`
-- reads (`src/upmovies/link/cluster.py`), as they stood when the call was made:
--
--   * A cluster call is one film in one daily link run. Its new stories are the film's stories
--     linked that day; the call is timed at the first of them (`run_at`).
--   * The existing events are the film's 25 most recent by `occurred_at` among those created
--     before `run_at`, numbered oldest first, each with its type, its confidence and the
--     headlines of its three most recent stories linked before `run_at`. That is all the model
--     is shown of an event: no cast list, no date.
--   * A new story is its title and the first 500 characters of its feed summary.
--
-- Four things the tables cannot give back, so the rebuild is close and not exact: stories the
-- same call rejected (their `film_id` was cleared), stories held for a later run, the order the
-- new stories were numbered in, and `occurred_at` as it stood that day (it is recomputed from
-- surviving stories). None of them changes which headlines an event showed.
--
-- The decision is read from the outcome. A story-sourced casting event gains a story after the
-- run that formed it only when the model answers with that event's number: the code's own
-- attaches (`dedup_attach`, `catalog_attach`) never target one.

\set post_start '2026-08-15'
\set post_end   '2026-11-14'
\pset footer off

-- Story-sourced, published casting events formed in the post-expansion window that hold more
-- than one story: the 94 events NEU-1091 read (...-neu-1091-casting-events.csv).
create temp view multi_casting as
select e.id, f.title as film, e.film_id, e.subject_key, e.created_at
from news.event e
join catalog.film f on f.id = e.film_id
where e.provenance = 'story' and e.event_type = 'casting' and e.status = 'published'
  and e.created_at >= :'post_start' and e.created_at < :'post_end'
  and (select count(*) from news.event_story es where es.event_id = e.id) > 1;

-- The 27 that file marks "over-merge: a later casting announcement".
create temp view over_merged as
select * from multi_casting
where film in (
    'Bad Influence', 'C.L.A.Y.', 'Compassionate Release', 'Copperhead', 'Deadlocked',
    'Egg Baby', 'Iron Jane', 'Lincoln in the Bardo', 'Lizard Music', 'Love Love', 'My Jesus',
    'Narcs', 'Naughty', 'Old Friends New Friends', 'One Night Out', 'Playmates', 'PREPPY',
    'Pumping Black', 'Scapegoat', 'Seasons', 'Supermax', 'Survive: The Game',
    'The Decline of F*cking Western Civilization', 'Throttled',
    'Untitled Fred Astaire Biopic', 'Upgraded 2');

-- The 62 it marks "one beat, or follow-up coverage of it": every multi-story casting event on
-- a film with none of its three over-merge verdicts. The five titles below are the films of the
-- other two verdicts ("a different kind of beat", "a story whose beat has its own event").
create temp view one_beat as
select * from multi_casting
where film not in (select film from over_merged)
  and film not in ('Bluefly', 'Cortés', 'If Love Should Die', 'Wet', 'Heat 2');

-- One row per cluster call the three sets below are made of.
--   over-merge    a call that attached to one of the 27 after the run that formed it
--   continuation  the same, into one of the 62
--   new-event     a call that formed a casting event on a film which already had a
--                 story-sourced casting event with a story in it
create temp view decision as
with attach as (
    select case when e.id in (select id from over_merged) then 'over-merge' else 'continuation' end
               as set_name,
           e.id as event_id, e.film, e.film_id, e.subject_key, s.linked_at::date as run_day
    from multi_casting e
    join news.event_story es on es.event_id = e.id
    join news.story s on s.id = es.story_id
    where s.linked_at::date > e.created_at::date
      and (e.id in (select id from over_merged) or e.id in (select id from one_beat))
    group by 1, 2, 3, 4, 5, 6
),
formed as (
    select 'new-event' as set_name, e.id as event_id, f.title as film, e.film_id, e.subject_key,
           e.created_at::date as run_day
    from news.event e
    join catalog.film f on f.id = e.film_id
    where e.provenance = 'story' and e.event_type = 'casting'
      and e.created_at >= :'post_start' and e.created_at < :'post_end'
      and exists (
          select 1
          from news.event e1
          join news.event_story es on es.event_id = e1.id
          join news.story s on s.id = es.story_id
          where e1.film_id = e.film_id and e1.provenance = 'story' and e1.event_type = 'casting'
            and e1.created_at::date < e.created_at::date
            and s.linked_at::date < e.created_at::date)
)
select d.*,
       (select min(s.linked_at) from news.story s
        where s.film_id = d.film_id and s.linked_at::date = d.run_day) as run_at
from (select * from attach union all select * from formed) d;

-- The existing events a call was shown, numbered as the prompt numbers them.
create temp view shown_event as
select d.set_name, d.event_id as decided_event_id, d.run_day, x.*
from decision d
cross join lateral (
    select row_number() over (order by e.occurred_at, e.id) as n, e.id, e.event_type,
           e.confidence, e.provenance,
           (select coalesce(jsonb_agg(h.title), '[]'::jsonb)
            from (select s.title
                  from news.event_story es
                  join news.story s on s.id = es.story_id
                  where es.event_id = e.id and s.linked_at < d.run_at
                  order by coalesce(s.published_at, s.fetched_at) desc
                  limit 3) h) as headlines
    from (select * from news.event e0
          where e0.film_id = d.film_id and e0.created_at < d.run_at
          order by e0.occurred_at desc, e0.id desc
          limit 25) e
) x;

-- The stories a decision placed: those the call put in the decided event.
create temp view placed_story as
select d.set_name, d.event_id as decided_event_id, d.run_day, s.id, s.source, s.title,
       left(coalesce(s.raw->>'summary', ''), 500) as summary, s.linked_at
from decision d
join news.event_story es on es.event_id = d.event_id
join news.story s on s.id = es.story_id
where s.linked_at::date = d.run_day;

\echo
\echo == A. The population ==
\echo
\echo A1. Over-merged casting events, the stories attached after the run that formed them, and the calls that attached them (27 / 44 / 39)
select count(distinct d.event_id) as events,
       (select count(*) from placed_story p where p.set_name = 'over-merge') as later_stories,
       count(*) as attach_calls
from decision d where d.set_name = 'over-merge';

\echo A2. Later-day stories that reached an over-merged event in the same call that formed it (0: every one is the model answering with an existing event)
select count(*) as same_call_later_day_stories
from over_merged e
join news.event_story es on es.event_id = e.id
join news.story s on s.id = es.story_id
where s.linked_at::date = e.created_at::date
  and s.published_at::date > (
      select min(s0.published_at)::date
      from news.event_story es0 join news.story s0 on s0.id = es0.story_id
      where es0.event_id = e.id);

\echo A3. The comparison sets: calls, stories placed and events
select d.set_name, count(*) as calls,
       (select count(*) from placed_story p where p.set_name = d.set_name) as stories,
       count(distinct case when d.set_name = 'new-event' then d.film_id else d.event_id end)
           as events_or_films
from decision d
group by 1 order by 1;

\echo
\echo == B. What each call was shown (read by hand; the verdicts are in ...-neu-2741-decisions.csv) ==
\echo
\echo B1. Every call, as the model saw it: existing events with their headlines, then the stories it placed
\pset format unaligned
\pset tuples_only on
select format(E'\n=== %s | %s | run %s | %s event %s [%s]\nEXISTING, as shown:\n%s\nPLACED:\n%s',
    d.set_name, d.film, d.run_day,
    case when d.set_name = 'new-event' then 'formed' else 'attached to' end,
    left(d.event_id::text, 8), array_to_string(d.subject_key, '; '),
    coalesce((select string_agg(format('  #%s %s/%s %s%s | %s', se.n, se.event_type, se.confidence,
                         se.provenance, case when se.id = d.event_id then ' <== TARGET' else '' end,
                         case when se.headlines = '[]'::jsonb then '(no headlines)'
                              else (select string_agg(t, ' || ')
                                    from jsonb_array_elements_text(se.headlines) t) end),
                     E'\n' order by se.n)
              from shown_event se
              where se.decided_event_id = d.event_id and se.run_day = d.run_day), '  (none)'),
    (select string_agg(format(E'  [%s] %s\n      %s', p.source, p.title,
                regexp_replace(p.summary, E'[\\n\\r]+', ' ', 'g')), E'\n' order by p.linked_at, p.id)
     from placed_story p
     where p.decided_event_id = d.event_id and p.run_day = d.run_day))
from decision d
order by d.set_name, d.film, d.run_day, d.event_id;
\pset tuples_only off
\pset format aligned

\echo
\echo == C. Counts that do not need reading ==
\echo
\echo C1. Story-sourced casting events with a headline that the call was shown: one, or more than one
-- Every call of the two sets. The CSV marks 2 over-merge calls (both shown one event) and 3
-- new-event calls (one shown one event, two shown more) as later_signing = no; the note's table
-- leaves those five out.
select d.set_name,
       case when n.shown = 1 then '1' else '2+' end as story_casting_events_shown,
       count(*) as calls
from decision d
cross join lateral (
    select count(*) as shown
    from shown_event se
    where se.decided_event_id = d.event_id and se.run_day = d.run_day
      and se.event_type = 'casting' and se.provenance = 'story' and se.headlines <> '[]'::jsonb
) n
where d.set_name <> 'continuation'
group by 1, 2 order by 1, 2;

\echo C2. Stories the create branch dropped as a restatement (link_note casting-recorded), post window
select count(*) as casting_recorded_rejects
from news.story s
where s.link_note = 'casting-recorded'
  and s.published_at >= :'post_start' and s.published_at < :'post_end';

\echo C3. Stories attached in the post window to a story-sourced casting event formed before it (not read here; the 94 events were all formed in the window)
select count(distinct e.id) as events, count(*) as stories
from news.event e
join news.event_story es on es.event_id = e.id
join news.story s on s.id = es.story_id
where e.provenance = 'story' and e.event_type = 'casting' and e.status = 'published'
  and e.created_at < :'post_start'
  and s.linked_at >= :'post_start' and s.linked_at < :'post_end'
  and s.linked_at::date > e.created_at::date;

\echo C4. Over-merge calls whose placed stories have mention rows, and those rows naming the casting beat
select count(distinct (p.decided_event_id, p.run_day)) as calls_with_mentions,
       count(*) as mention_rows,
       count(*) filter (where sp.features->>'event_type' = 'casting') as on_the_casting_beat
from placed_story p
join news.story_person sp on sp.story_id = p.id
where p.set_name = 'over-merge';

\echo
\echo == D. Rows for ...-neu-2741-decisions.csv (decision and the three hand-read columns are added to these) ==
\echo
\pset format csv
select d.set_name, d.film, d.run_day, left(d.event_id::text, 8) as event,
       (select count(*) from shown_event se
        where se.decided_event_id = d.event_id and se.run_day = d.run_day
          and se.event_type = 'casting' and se.provenance = 'story'
          and se.headlines <> '[]'::jsonb) as story_casting_events_shown,
       (select string_agg(p.source || ': ' || p.title, ' || ' order by p.linked_at, p.id)
        from placed_story p
        where p.decided_event_id = d.event_id and p.run_day = d.run_day) as placed_headlines,
       (select string_agg(format('#%s %s %s: %s', se.n, se.provenance, se.event_type,
                   case when se.headlines = '[]'::jsonb then '(no headlines)'
                        else (select string_agg(t, ' | ')
                              from jsonb_array_elements_text(se.headlines) t) end),
               ' || ' order by se.n)
        from shown_event se
        where se.decided_event_id = d.event_id and se.run_day = d.run_day) as shown_events
from decision d
order by d.set_name, d.film, d.run_day, d.event_id;
\pset format aligned

\echo
\echo == E. Replay payloads: one JSON object per call, the user message assemble_cluster_payload builds ==
\echo
-- `placed` are the story numbers this decision is about; `was` is what production did with
-- them. For a new-event or continuation call that is also the right answer; for an over-merge
-- call the right answer is the CSV's `later_signing` column (a new event when it is yes).
-- Two events formed by one call print that call twice (Snoop, 08-26 and 08-27): 95 rows are 92
-- distinct calls. `release_date` is the film's today, not as of the run, and the key order is
-- jsonb's, not the prompt's.
\pset format unaligned
\pset tuples_only on
select jsonb_build_object(
    'set', d.set_name,
    'film', d.film,
    'run_day', d.run_day,
    'event', left(d.event_id::text, 8),
    'was', case when d.set_name = 'new-event' then 'create' else 'attach' end,
    'was_existing', (select se.n from shown_event se
                     where se.decided_event_id = d.event_id and se.run_day = d.run_day
                       and se.id = d.event_id),
    'placed', b.placed,
    'payload', jsonb_build_object(
        'as_of_date', d.run_day,
        'film', jsonb_build_object(
            'title', d.film,
            'year', extract(year from f.release_date)::int,
            'release_date', f.release_date),
        'existing_events', coalesce(
            (select jsonb_agg(jsonb_build_object('event', se.n, 'type', se.event_type,
                        'confidence', se.confidence, 'headlines', se.headlines) order by se.n)
             from shown_event se
             where se.decided_event_id = d.event_id and se.run_day = d.run_day), '[]'::jsonb),
        'new_stories', b.stories))
from decision d
join catalog.film f on f.id = d.film_id
cross join lateral (
    select jsonb_agg(q.n order by q.n) filter (where q.placed) as placed,
           jsonb_agg(jsonb_build_object('n', q.n, 'title', q.title, 'summary', q.summary)
                     order by q.n) as stories
    from (
        select row_number() over (order by s.linked_at, s.id) as n, s.title,
               left(coalesce(s.raw->>'summary', ''), 500) as summary,
               exists (select 1 from news.event_story es
                       where es.story_id = s.id and es.event_id = d.event_id) as placed
        from news.story s
        where s.film_id = d.film_id and s.linked_at::date = d.run_day
    ) q
) b
order by d.set_name, d.film, d.run_day, d.event_id;
