-- NEU-3012: production's own tokens for the monthly projection (D-3012.9).
--
-- Run against the local copy of production (`task db:refresh`), whose last ingest run ends the
-- window:
--
--     docker exec -i tbc_postgresql_db psql -U root -d upmovies -q \
--         < docs/measurements/2026-12-12-neu-3012-queries.sql
--
-- The window is the 30 days up to the local copy's last ingest run. "Warm" is a call that
-- followed the previous call of the same stage within 5 minutes, the lifetime of Claude's
-- default prompt cache; every other call would write the prefix.

\pset footer off

\echo '== A. the window'
SELECT max(finished_at) - interval '30 days' AS window_start, max(finished_at) AS window_end
FROM ingest.ingest_run;

\echo '== B. per stage: calls, warm calls, tokens and cost over the window'
WITH win AS (
    SELECT max(finished_at) - interval '30 days' AS lo, max(finished_at) AS hi
    FROM ingest.ingest_run
),
calls AS (
    SELECT c.*,
           c.created_at - lag(c.created_at) OVER (PARTITION BY c.stage ORDER BY c.created_at)
               AS since_prev
    FROM ingest.llm_call c, win
    WHERE c.created_at > win.lo AND c.created_at <= win.hi
)
SELECT stage,
       provider,
       model,
       count(*) AS calls,
       count(*) FILTER (WHERE since_prev <= interval '5 minutes') AS warm_calls,
       sum(input_tokens) AS uncached_input,
       sum(cache_read_input_tokens) AS cache_read,
       sum(cache_creation_input_tokens) AS cache_write,
       sum(input_tokens + cache_read_input_tokens + cache_creation_input_tokens) AS total_input,
       sum(output_tokens) AS output,
       max(input_tokens + cache_read_input_tokens + cache_creation_input_tokens) AS largest_prompt,
       round(sum(cost_usd), 4) AS cost_usd
FROM calls
GROUP BY stage, provider, model
ORDER BY stage, provider, model;

\echo '== C. link prompts, largest first: the input to the Haiku 5.5 long-prompt check'
WITH win AS (
    SELECT max(finished_at) - interval '30 days' AS lo, max(finished_at) AS hi
    FROM ingest.ingest_run
)
SELECT input_tokens + cache_read_input_tokens + cache_creation_input_tokens AS prompt_tokens
FROM ingest.llm_call c, win
WHERE c.stage = 'link' AND c.created_at > win.lo AND c.created_at <= win.hi
ORDER BY prompt_tokens DESC
LIMIT 10;
