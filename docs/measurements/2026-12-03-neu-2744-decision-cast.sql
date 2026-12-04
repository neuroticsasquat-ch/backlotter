-- NEU-2744 — the cast each NEU-2741 decision's film had recorded when the call ran, and the
-- casting mentions production extracted for its placed stories.
--
-- Read-only. The re-route check subtracts `recorded_cast` from the placed stories' casting
-- mentions, and `recorded_cast` is `recorded_subject_names(event_types=("casting",))`: every name
-- in `subject_key` on the film's casting events. This rebuilds it per decision from the events
-- created before the call (`run_at`), over the same decisions NEU-2741 read. It also lists the
-- names on the film's catalog credit events, which the create branch's `catalog_attach` looks up.
--
-- It reads the NEU-2741 file's temp views (`decision` and the rest), so it runs after that file
-- in one psql session. psql reads both from stdin, where `\ir` cannot resolve a path, and the
-- NEU-2741 sections print too: keep this file's rows by their key.
--
--   cat docs/measurements/2026-12-03-neu-2741-queries.sql \
--       docs/measurements/2026-12-03-neu-2744-decision-cast.sql \
--     | docker exec -i tbc_postgresql_db psql -U root -d upmovies -q \
--     | grep '^{"set".*"recorded_cast"' > decision-cast.jsonl
--
-- Close, not exact: `subject_key` is read as it stands today, and a catalog event's key grows
-- when a later story `catalog_attach`es to it, so a catalog card can carry a name it did not
-- carry on the day. A story-sourced event's key is written once, at create, and never grows.

\pset format unaligned
\pset tuples_only on
select jsonb_build_object(
    'set', d.set_name,
    'film', d.film,
    'run_day', d.run_day,
    'event', left(d.event_id::text, 8),
    'recorded_cast', coalesce(
        (select jsonb_agg(distinct k order by k)
         from news.event e
         cross join lateral unnest(e.subject_key) k
         where e.film_id = d.film_id and e.event_type = 'casting' and e.created_at < d.run_at),
        '[]'::jsonb),
    'catalog_credit_names', coalesce(
        (select jsonb_agg(distinct k order by k)
         from news.event e
         cross join lateral unnest(e.subject_key) k
         where e.film_id = d.film_id and e.provenance = 'catalog'
           and e.event_type in ('casting', 'crew_attached') and e.created_at < d.run_at),
        '[]'::jsonb),
    -- The film's TMDB cast as of the call, for the variant that also subtracts it: today's
    -- cast credits less those TMDB added after `run_at`. A credit removed since is missed.
    'tmdb_cast', coalesce(
        (select jsonb_agg(distinct p.name order by p.name)
         from catalog.film_credit c
         join catalog.person p on p.id = c.person_id
         where c.film_id = d.film_id and c.credit_type = 'cast'
           and not exists (
               select 1 from catalog.film_credit_change x
               where x.film_id = c.film_id and x.person_id = c.person_id
                 and x.credit_type = 'cast' and x.change = 'added' and x.changed_at >= d.run_at)),
        '[]'::jsonb),
    -- The mentions production itself extracted for the placed stories on the day
    -- (`news.story_person`, written by `_record_mentions`), for scoring the check on what
    -- production saw rather than on the replay's replies.
    'production_mentions', coalesce(
        (select jsonb_agg(jsonb_build_object(
                    'name', sp.name_as_written, 'department', sp.department,
                    'event_type', sp.features->>'event_type')
                order by p.linked_at, p.id, sp.id)
         from placed_story p
         join news.story_person sp on sp.story_id = p.id
         where p.decided_event_id = d.event_id and p.run_day = d.run_day),
        '[]'::jsonb))
from decision d
order by d.set_name, d.film, d.run_day, d.event_id;
