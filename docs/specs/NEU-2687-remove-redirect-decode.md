# NEU-2687 — Remove the redirect-decode machinery and drop the Google columns

**Ticket:** NEU-2687 · **Story:** NEU-2680 · **Project spec:**
`bl-admin-managed-feeds-project-spec.md` (AF-16) · **ADR:**
`../adr/0032-feeds-are-admin-managed-rows-and-the-only-trust-decision.md` · **Builds on:**
NEU-2686 (`NEU-2686-remove-source-quality-gate.md`), which must be merged and deployed first

Written by `/personal:planit NEU-2680` on 2026-12-02. The project spec and the ticket cover
most of this. This file adds what they miss, and governs where it differs from the ticket's
Definition of done.

## Problem

Google News story URLs are redirects, so the app grew a decoder: `news/resolve.py`, a retry
pass in synthesize, and `resolved_url`, `resolve_state` and `resolve_attempts` on
`news.story`. `story.outlet` holds the publisher name only Google stories needed. No Google
story is fetched (NEU-2681) and the old ones are deleted (NEU-2682), so every pass selects
nothing and the four columns are null or default on every remaining row.

Reading the shipped code turned up four things the ticket does not cover:

- The admin resolution API returns `story.outlet`, and `AdminResolution.tsx` renders it. Trade
  stories never set it, so that page shows "Unknown outlet" on every row today.
- `scripts/audit_source_roi.py` imports `link.google_cleanup.GOOGLE_SOURCE_PREFIX` and reads
  `Story.outlet`. It breaks when this ticket lands.
- After NEU-2686, `link/cluster.py` no longer calls `domain_for_story`. The ticket lists it as
  a caller; the callers are the two resolve pipelines only.
- The synthesize run's `detail` line carries a `urls marked …` clause that two tests assert.

## Decisions

**D-2687.1 — The decoder and everything that existed for it is deleted.**

| Path | Note |
|---|---|
| `src/upmovies/news/resolve.py` | |
| `src/upmovies/synthesize/url_resolution.py` | |
| `src/upmovies/link/google_cleanup.py` | |
| `scripts/cleanup_google_sources.py`, `scripts/delete_google_stories.py` | their job is done |
| `scripts/audit_source_roi.py` | D-2687.5 |
| `reject_stories_and_repair_events` and `EventRepairReport` in `link/event_repair.py` | no caller is left; `repair_drifted_occurred_at` and `OccurredAtDriftReport` stay |

`synthesize/pipeline.py` loses the two imports (`:30`, `:39`), the four `url_resolve_*`
parameters (`:234-237`) and the resolution step (`:263-273`). Its `detail` line ends after
`"; {failed} failed"`: the `urls marked …` clause goes with the step that produced it.
`pipeline_run.py` drops the three arguments (`:265-267`). `config.py` drops
`URL_RESOLVE_PER_RUN`, `URL_RESOLVE_MAX_ATTEMPTS` and `URL_RESOLVE_DELAY_SECONDS`
(`:480-482`). No compose file or `.env.example` seeds them.

**D-2687.2 — `domain_for_story` takes a URL alone.** In `news/domain.py`:
`domain_for_story(url: str) -> str | None`, which is `normalize_domain(url)` under the name
the resolve pipelines already use. The `is_google_news_url` check goes with the module it came
from. The two callers pass `story.url`: `link/resolve/pipeline.py:416` and
`link/resolve/org_pipeline.py:205`. Their cache docstrings (`pipeline.py:747-748`,
`org_pipeline.py:471-472`) stop explaining a missing domain by an unresolved redirect: a
domain is `None` only when the URL has no registrable domain.

`news.resolution_cache` rows are untouched. For a trade story `resolved_url` was always null,
so the key every existing row was written under is the one this still computes.

**D-2687.3 — `public/sources.py` reads the story directly.** `source_url(story)` returns
`story.url` and `outlet_label(story)` returns `story.source`. Both functions stay as the one
place the public read models, the digest and the admin resolution page ask for a story's link
and label; `cap_sources` is unchanged. No change to how chips are capped or deduplicated.

**D-2687.4 — The admin resolution page shows the feed name.** Decided with Tom on
2026-12-02. `ResolutionStoryOut.outlet` stays in the response, and `routers/resolution_admin.py`
fills it with `outlet_label(row.story)`, so it carries the feed's name. The field's type
becomes `str`; the frontend type `outlet: string | null` still accepts it, so this ticket
stays backend-only and the page starts showing "Deadline" where it showed "Unknown outlet".

*Rejected:* removing the field. It is the cleaner contract, and it would add a frontend change
and a deploy order to a ticket the milestone scopes as backend only.
*Rejected:* keeping it always null. It leaves a dead field in the contract and the page's
placeholder on every row.

**D-2687.5 — `scripts/audit_source_roi.py` is deleted.** The project spec's rule for it: delete
it if it depends on what is removed, keep it if it only reads stories and runs. It depends on
`GOOGLE_SOURCE_PREFIX` and `Story.outlet`, and its report is built around Google buckets and
an outlet-overlap column that have no meaning with one kind of source. Its trade buckets name
Collider, SlashFilm and Empire, none of which is a feed today. A per-feed volume count is on
the Feeds page (`story_count`).

**D-2687.6 — One migration drops the four columns, in this deploy.** Model first: remove
`outlet` (`news/models.py:93`), `resolved_url`, `resolve_state`, `resolve_attempts`
(`:108-110`) and `ck_story_resolve_state` (`:76-79`). Then
`task makemigration -- "drop the google columns from news.story"`. `upgrade` drops the
constraint and the four columns. `downgrade` re-adds them as they were (`resolved_url` and
`outlet` nullable text; `resolve_state` text not null default `'none'`; `resolve_attempts`
integer not null default `0`) and the constraint under its name, so the head revision
round-trips. Values are not restored.

**D-2687.7 — The drop ships with the code, as a recorded exception to ADR-0031's migration
rule.** Same decision as NEU-2686 (its D-2686.7), with a larger cost here that Tom accepted on
2026-12-02. `select(Story)` names every mapped column, so the *previous* image fails on any
story read once the columns are gone:

- **The outgoing API container.** From the moment the new container finishes
  `alembic upgrade head` until traffic moves to it, story-reading requests on the old
  container return 500: the home feed, the calendar, the timeline and uncached film pages.
  Entity pages already in the edge cache are served from it. This is seconds, on every deploy
  of this ticket, and cannot be avoided by timing.
- **A run mid-flight on the worker.** Avoided by the walked no-run-live step below.
- **A job starting on the old worker image.** Refused by the schema check, with a down ping.

*Rejected:* unmapping the columns here and dropping them in a later ticket. It removes the
API window and needs a pending-drop exemption in the migration parity test plus a third
ticket. Not worth it for a window of seconds.

## Tests

Deleted, with the code they test:

- `tests/unit/news/test_resolve.py`
- `tests/integration/synthesize/test_url_resolution.py`
- `tests/integration/link/test_google_cleanup.py`
- `tests/integration/scripts/test_delete_google_stories.py`
- `tests/integration/news/test_story_outlet.py`

Edited:

| File | Change |
|---|---|
| `tests/integration/link/test_event_repair.py` | The four `reject_stories_and_repair_events` tests (`:58-113`) go; the four `repair_drifted_occurred_at` tests stay. |
| `tests/integration/synthesize/test_pipeline.py` | Delete `test_synthesize_invokes_url_resolution_for_run_events`, `test_synthesize_resolution_crash_keeps_summary` and `test_detail_reports_marked_google_news_story`. The detail assertion at `:257` loses its `urls marked …` clause. |
| `tests/unit/news/test_domain.py` | `domain_for_story` takes one URL. The "prefers resolved" and "unresolved Google is none" cases go; the direct-publisher case stays. |
| `tests/unit/public/test_sources.py` | The `_story` helper drops `outlet` and `resolved_url`. `outlet_label` returns `source`; `source_url` returns `url`. The two "prefers resolved" tests and the Google fallback test go; the dedupe tests use distinct `source` values. |
| `tests/fixtures/public.py:218-219` | Stop passing `outlet` and `resolved_url`. |
| `tests/integration/routers/test_public_films.py` | The two `resolved_url` tests (`:152-195`) become one: the source url is the story's `url`. Sources at `:141` use a feed name. |
| `tests/integration/routers/test_public_feed.py:129`, `tests/integration/app/test_digest_sender.py:697-700` | Use a feed name as `source`; drop `resolved_url`. |
| `tests/integration/routers/test_resolution_admin.py` | `_story` drops `outlet` and sets `source="Deadline"`; the three `"outlet": "Deadline"` expectations stay and now prove D-2687.4. |
| `tests/integration/news/test_models.py` | Drop the three resolve assertions (`:13-15`); use a feed name as `source`. |
| `tests/unit/test_config.py:297-319` | The two `url_resolve` tests go. |

Added: a public feed test showing a source chip's label is the story's `source` and its link
is the story's `url` (the ticket's criterion; the rewritten `test_public_films` case may be
the one that carries it, as long as one named test asserts both).

## Documents

- `CONTEXT.md` **Outlet** (`:262-264`): the publisher behind a story, which is its feed. No
  resolution step.
- `docs/adr/0032-…md`: the status line drops "Not yet built: nothing changes in production
  until that project's tickets land."
- `CLAUDE.md` (companion docs, ADR line): drop "0032 is accepted and not yet built."
- `CLAUDE.md` and `AGENTS.md` hold no other mention of URL resolution; nothing else to remove.
- `link/event_repair.py:1-3` (module docstring) and `scripts/backfill_event_occurred_at.py:4`
  stop naming the Google and blocked-domain cleanups as callers.

## Acceptance criteria

- [ ] `grep -rni "google\|resolved_url\|resolve_state\|resolve_attempts\|url_resolve" src scripts`
      prints only the two Google Calendar comments in `src/upmovies/public/ical.py`.
- [ ] `grep -rn "\.outlet\b\|outlet=" src scripts` prints only the `ResolutionStoryOut`
      construction in `routers/resolution_admin.py`.
- [ ] `tests/integration/test_migrations.py` passes with the four columns and
      `ck_story_resolve_state` gone, and the head revision round-trips.
- [ ] A named public test shows a source chip's label is the story's `source` and its link is
      the story's `url`.
- [ ] `GET /admin/resolution` returns `story.outlet` equal to the story's `source`
      (`test_resolution_admin.py`).
- [ ] A synthesize pipeline test runs with no `url_resolve_*` argument, and the run's `detail`
      has no `urls` clause.
- [ ] `python -c "import scripts.backfill_event_occurred_at"` succeeds in the container.
- [ ] `CONTEXT.md` **Outlet** no longer mentions resolving a redirect; ADR-0032's status and
      `CLAUDE.md` no longer say "not yet built".
- [ ] `task format`, then `task test && task lint && task typecheck` pass.

## Manual steps

Before the merge, in order. Each is checked, not assumed.

1. **NEU-2686 is deployed on both resources**, and the worker has run at least one job on it.
2. **The columns are empty.** Against prod Postgres, read-only:

   ```sql
   SELECT count(*) FILTER (WHERE source LIKE 'Google News:%') AS google_stories,
          count(*) FILTER (WHERE resolved_url IS NOT NULL)    AS with_resolved_url,
          count(*) FILTER (WHERE outlet IS NOT NULL)          AS with_outlet,
          count(*) FILTER (WHERE resolve_state <> 'none')     AS resolve_state_set,
          count(*) FILTER (WHERE resolve_attempts > 0)        AS attempted
   FROM news.story;
   ```

   Every count is expected to be 0; paste the row into the PR. **Stop** if `google_stories`
   is not 0 (NEU-2682's script has not finished) or if `with_resolved_url` or `with_outlet` is
   not 0: those stories' public link or label would change, and that needs a decision first.
3. **No run is live.** `SELECT kind, started_at FROM ingest.ingest_run WHERE status = 'running';`
   returns no row. Merge outside 04:00 to 12:00 UTC and not within ten minutes of the top of
   the hour.
4. Merge. Both resources deploy. Expect a burst of 500s in Bugsink from the outgoing API
   container for the seconds of the swap (D-2687.7). If the worker's deploy is refused,
   redeploy it by hand once the run ends.

After the deploy:

5. Remove `URL_RESOLVE_PER_RUN`, `URL_RESOLVE_MAX_ATTEMPTS` and `URL_RESOLVE_DELAY_SECONDS`
   from both Coolify resources, where set. Not needed for boot.
6. Open `/admin/resolution`: rows name their feed, not "Unknown outlet".

## Out of scope

- The source-quality gate: NEU-2686.
- Removing `outlet` from the resolution API's response, or any frontend change.
- Any change to how source chips are capped or deduplicated.
- A replacement for the source ROI audit.
