-- NEU-2778 — each NEU-2741 decision's film status and release date as they stood when the call
-- ran, so the scorer can apply the stale-stage skip `apply_cluster_decisions` ships with: an
-- attach to a casting event is never re-routed on a film whose casting beats are stale
-- (`is_stale_stage`: status Post Production or Released, or a release date before the run).
--
-- Read-only, and run like `2026-12-03-neu-2744-decision-cast.sql`: after the NEU-2741 file, in
-- one psql session, keeping this file's rows by their key.
--
--   cat docs/measurements/2026-12-03-neu-2741-queries.sql \
--       docs/measurements/2026-12-03-neu-2778-film-stage.sql \
--     | docker exec -i tbc_postgresql_db psql -U root -d upmovies -q \
--     | grep '^{"set".*"status"' > film-stage.jsonl
--
-- Each field is rebuilt from `catalog.film_field_change`: the last change before `run_at`, else
-- the value the first change after it replaced, else the film's value today. Close, not exact:
-- a value set before change tracking began and never changed since reads as today's.

\pset format unaligned
\pset tuples_only on
select jsonb_build_object(
    'set', d.set_name,
    'film', d.film,
    'run_day', d.run_day,
    'event', left(d.event_id::text, 8),
    'status', coalesce(
        (select c.new_value #>> '{}' from catalog.film_field_change c
         where c.film_id = d.film_id and c.field = 'status' and c.changed_at < d.run_at
         order by c.changed_at desc limit 1),
        (select c.old_value #>> '{}' from catalog.film_field_change c
         where c.film_id = d.film_id and c.field = 'status' and c.changed_at >= d.run_at
         order by c.changed_at limit 1),
        f.status),
    'release_date', coalesce(
        (select c.new_value #>> '{}' from catalog.film_field_change c
         where c.film_id = d.film_id and c.field = 'release_date' and c.changed_at < d.run_at
         order by c.changed_at desc limit 1),
        (select c.old_value #>> '{}' from catalog.film_field_change c
         where c.film_id = d.film_id and c.field = 'release_date' and c.changed_at >= d.run_at
         order by c.changed_at limit 1),
        f.release_date::text))
from decision d
join catalog.film f on f.id = d.film_id
order by d.set_name, d.film, d.run_day, d.event_id;
