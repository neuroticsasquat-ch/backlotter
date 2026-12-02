# bl: Admin-Managed Feeds — project spec

**Status:** approved design, scaffolded in Linear by `/personal:projectit` (2026-12-01)
**Builds on:** ADR-0001 (trade feeds only, Google News paused), which this project supersedes
through ADR-0032. NEU-456 (the admin Sources page) and NEU-717 (the Google pause) are the work
it removes.
**Repo:** `backlotter` (backend at the root, frontend under `frontend/`)
**Glossary:** `CONTEXT.md` changes are listed in §5 and land with the tickets that make them
true. Its terms are enforced in code, so the glossary does not change ahead of the code.
**ADR:** [ADR-0032](../adr/0032-feeds-are-admin-managed-rows-and-the-only-trust-decision.md),
accepted and not yet built.

This document is the project-wide spec that `/personal:implementit` falls back to for any
ticket in the project. It records the outcome of the project-shaping interview held with Tom
on 2026-12-01 (a `/grilling` pass inside `/projectit`): every decision, what it changes about
what ships today, and the milestone contracts.

---

## 1. Purpose

News ingestion reads its **trade feeds** from a tuple in `news/feeds.py`. Adding a feed,
fixing a moved URL or switching off a noisy outlet is a code change and a deploy.

This project moves the feeds into a table an admin manages from the web app. It also removes
two things that exist only because stories once came from sources nobody chose:

- **Google News ingestion**, paused since ADR-0001 and never resumed, with its redirect-decode
  machinery and its historical stories.
- **The source-quality gate**: the LLM domain judge, trust tiers, admin overrides, the
  confidence downgrade and the admin Sources page.

After the project every story comes from a feed an admin added. A feed being enabled is the
only trust decision the system makes about where a story came from.

## 2. Scope

**In scope**

- A `news.feed` table, seeded with today's 8 feeds, read by the feeds run.
- A `feed_id` foreign key on `news.story`.
- An admin API and an admin **Feeds** page: list, add, edit, enable/disable, delete-if-empty.
- A fetch-and-parse check when a feed's URL is saved.
- Per-feed last-fetch health on the feed row and on the page.
- Removal of all Google News code, settings, columns and stories.
- Removal of the source-quality gate, backend and frontend.

**Not in scope**

- Per-feed cadence, priority, or a per-feed trust flag. Every feed is fetched on every pass.
- A fetch history table. Only the last fetch per feed is kept.
- Changing what a run reports when every feed fails. It still reports `succeeded` (AF-12).
- Re-computing the confidence of events that were downgraded by the gate in the past.
- Re-rendering summaries after a feed is renamed.
- Validating redirects on the scheduled fetch. Only the save-time check validates hops (AF-9).
- Any Google News replacement.

## 3. Today, in one paragraph

`news/feeds.py` holds 8 `FeedSource(name, url)` trade feeds, 4 Google broad queries and the
per-film Google search. `run_feeds_ingest` fetches the trade feeds (Phase A) and, when
`NEWS_GOOGLE_ENABLED` and `FEEDS_PER_FILM_ENABLED` are both on, one Google search per active
film (Phase B). A story records its feed as the string `story.source`, which is also the label
readers see (`public/sources.py::outlet_label` returns `story.outlet or story.source`; only
Google stories ever set `outlet`). In the link stage, `link/source_stage.py` decodes Google
redirect URLs into `story.resolved_url`, has the `source_judge` LLM stage tier unknown
publisher domains into `news.source_domain`, and hard-drops stories from admin-blocked
domains. `link/cluster.py` downgrades an event to `rumored` when its best source tier is
`low`. Synthesize runs a second decode pass (`synthesize/url_resolution.py`). The admin
Sources page (`/admin/sources`) lists domains and sets overrides. The daily chain runs feeds
with per-film on; the hourly pass runs it with per-film off.

## 4. Decisions

IDs are stable. Tickets and PRs cite them.

### Feeds in the database

**AF-1 — Only trade feeds become rows.** Table `news.feed`:

| Column | Type | Notes |
|---|---|---|
| `id` | uuid PK | `gen_random_uuid()` |
| `name` | text, not null | unique (`uq_feed_name`). The label readers see. |
| `url` | text, not null | unique (`uq_feed_url`) |
| `enabled` | boolean, not null | default `true` |
| `last_fetched_at` | timestamptz, null | set on every attempt |
| `last_fetch_status` | text, null | `ok` or `failed` (`ck_feed_last_fetch_status`) |
| `last_fetch_error` | text, null | exception type and message, cut to 500 chars; null on `ok` |
| `last_succeeded_at` | timestamptz, null | set only on `ok` |
| `created_at`, `updated_at` | timestamptz, not null | `now()` |

The model lives in `news/models.py` (already registered through `upmovies/models.py`).

**AF-2 — A story points at its feed by foreign key.** `news.story.feed_id` is a nullable uuid
FK to `news.feed.id`, `ON DELETE RESTRICT`, indexed (`ix_story_feed_id`). `story.source` stays
and stays the display label, so no public read path changes. The fetcher writes both:
`source = feed.name`, `feed_id = feed.id`.
*Rejected:* dropping `story.source` and joining for the label. It would touch the feed, film
page, digest and summarizer queries for no reader-visible gain.

**AF-3 — The migration seeds today's 8 feeds.** Names and URLs are literals in the migration,
copied from `news/feeds.py` as it stands, not imported from application code. The same
migration backfills `story.feed_id` by `story.source = feed.name`.

A feed is seeded `enabled = false` when `news.source_domain` holds `admin_override = 'block'`
for its publisher domain. The domain per feed is a literal in the migration: `deadline.com`,
`variety.com`, `hollywoodreporter.com`, `screenrant.com`, `indiewire.com`,
`filmmakermagazine.com`, `thewrap.com`, `screendaily.com`. This is what stops the gate's
removal from quietly un-blocking a feed. Whether any is blocked in prod today is **not
verified** (§8).

Tests build the schema with `create_all`, so they get no seed. Tests that need feeds create
them in a fixture.

**AF-4 — The feeds run reads enabled feeds.** `run_feeds_ingest` loads the enabled rows
once, at the start of the run, ordered by name. A feed disabled mid-run is still fetched by
that run. Per-feed error isolation is unchanged. After each feed, in the same commit as its
stories, the run writes the feed's health columns:

- success: `last_fetched_at = now`, `last_fetch_status = 'ok'`, `last_succeeded_at = now`,
  `last_fetch_error = null`
- failure: `last_fetched_at = now`, `last_fetch_status = 'failed'`, `last_fetch_error` set;
  `last_succeeded_at` untouched

`news/feeds.py` is deleted; nothing reads a feed list from code.

**AF-5 — No enabled feed fails the run.** If the run finds zero enabled feeds it finalizes
`failed` with error `no enabled feeds`. The deadman fires and the daily chain stops before
link. An empty list is a misconfiguration, not a quiet day.
*Rejected:* having the API refuse to disable the last feed. It hides the state from the page
without making the run safe against it.

### The admin API

**AF-6 — Endpoints.** Router `routers/feeds_admin.py`, prefix `/admin/feeds`,
`Depends(require_current_admin)` on the router, `Depends(require_csrf)` on every mutation,
following `routers/sources_admin.py`. Layering as elsewhere: router → service
(`news/feed_service.py`) → model. The router owns the commit.

| Method | Path | Body | Success |
|---|---|---|---|
| `GET` | `/admin/feeds` | — | `200`, `FeedOut[]` ordered by name |
| `POST` | `/admin/feeds` | `{name, url}` | `201`, `FeedOut` (created enabled) |
| `PATCH` | `/admin/feeds/{id}` | any of `{name, url, enabled}` | `200`, `FeedOut` |
| `DELETE` | `/admin/feeds/{id}` | — | `204` |

`FeedOut` = `{id, name, url, enabled, last_fetched_at, last_fetch_status, last_fetch_error,
last_succeeded_at, story_count, created_at, updated_at}`. `story_count` is the number of
stories with that `feed_id`.

Errors use the app's `detail` code strings:

| Status | `detail` | When |
|---|---|---|
| 404 | `feed_not_found` | unknown id |
| 409 | `feed_name_taken` | another feed has that name |
| 409 | `feed_url_taken` | another feed has that URL |
| 409 | `feed_has_stories` | `DELETE` on a feed with one or more stories |
| 422 | `feed_url_invalid` | not `https`, or the host is not public (AF-9) |
| 422 | `{"code": "feed_check_failed", "reason": "<text>"}` | the save-time check failed (AF-8) |

`name` is trimmed and must be 1–80 characters. `url` is trimmed.

**AF-7 — Disable keeps everything; delete needs an empty feed.** Disabling stops fetching.
The feed's stories and the events they are on stay published. Deleting is for a mistaken
entry: the API refuses it with `feed_has_stories` when any story points at the feed, and the
FK's `RESTRICT` is the backstop.
*Rejected:* a delete that purges the feed's stories and repairs their events. It is
destructive, and it would keep `link/event_repair.py`'s reject-and-repair path alive.

**AF-8 — Saving a URL checks it.** On `POST`, and on a `PATCH` that changes `url`, the
service fetches the URL before writing: the fetcher's User-Agent, redirects followed, 15 s
timeout. It parses the body with the fetcher's own `parse_feed` and requires at least one
entry with a URL and a title. Anything else refuses the save with `feed_check_failed` and a
reason a person can act on: `HTTP 403`, `timed out`, `not a feed`, `feed has no entries`.

A `PATCH` that only renames or toggles `enabled` runs no check. Re-enabling a feed whose URL
has since died is allowed; the next run marks it `failed`.

The User-Agent, the timeout default and `parse_feed` are shared with the fetcher, not copied.
The check writes no health columns: those record scheduled fetches only.

**AF-9 — The check only fetches public https URLs.** The scheme must be `https`. The host
must resolve only to public addresses: loopback, private, link-local, multicast and reserved
ranges are refused with `feed_url_invalid`. Every redirect hop is validated the same way, up
to 5 hops. The endpoint is admin-only, but it is still a server-side fetch of a typed URL.

**AF-10 — Renaming rewrites the label.** A `PATCH` that changes `name` also runs
`UPDATE news.story SET source = :new WHERE feed_id = :id` in the same transaction, so a
feed's old and new citations stay one outlet on source chips. Summaries already rendered are
not re-rendered.

### The admin page

**AF-11 — The Feeds page replaces the Sources page.** Route `admin/feeds`, page
`pages/AdminFeeds.tsx`, API module `api/feeds.ts` with TanStack Query hooks beside the
fetchers, on `apiFetch`. In `ADMIN_NAV_ITEMS`, **Feeds** takes the place of **Sources**. The
`admin/sources` route, `pages/AdminSources.tsx`, `api/sources.ts`, the `SourceDomain` /
`SourceOverride` / `SourceTier` types and their MSW handlers and tests are deleted in the same
change.

The page shows one row per feed: name, URL, an enabled toggle, last fetch (relative time and
an ok/failed badge, with the error text on a failed row), last success, story count, and Edit
and Delete actions. Delete is disabled, with the reason, when `story_count > 0`.

Add and Edit are a name and a URL. A save that runs the check (AF-8) takes seconds, so it is
not optimistic: the form shows a pending state ("Checking feed…") and, on
`feed_check_failed`, the server's `reason` beside the URL field. The enabled toggle is
optimistic with rollback, as the override control on the Sources page was.

### What does not change about runs

**AF-12 — A run where every feed fails still reports `succeeded`.** Unchanged, and not in
scope. Per-feed health (AF-4) is what makes a dead feed visible now.

**AF-13 — Daily and hourly become the same pass.** With per-film search gone, the `feeds`
step of the daily chain and the hourly pass call the same function with the same arguments.
Both slots stay: the daily chain still needs fresh stories before link.

### Google News is removed

**AF-14 — Fetching goes first.** Removed: the 4 broad queries, the per-film search (fetcher
Phase B, `_looks_blocked`, `_film_titles`), `news/title_match.py`, `news/outlet.py`,
`scripts/measure_title_filter.py`, the `?per_film=` parameter on the admin feeds trigger and
`per_film_override` in `pipeline_run.py`. `parse_feed` stops resolving an outlet and the
fetcher stops writing `story.outlet`. `FeedsIngestResult` loses `films_queried`, `blocked`
and `stories_filtered`. The run's detail line becomes
`"<n> feeds ok, <n> failed, <n> stories inserted"`.

Five settings are removed: `NEWS_GOOGLE_ENABLED`, `FEEDS_PER_FILM_ENABLED`,
`FEEDS_PER_FILM_THROTTLE_SECONDS`, `PER_FILM_TITLE_FILTER_ENABLED`,
`PER_FILM_TITLE_MATCH_MIN_RATIO`. `Settings` ignores unknown env vars (`extra="ignore"`), so a
value left in Coolify does not break boot; removing it there is a tidy-up, not a deploy step.

**AF-15 — The historical stories are deleted by a script.**
`scripts/delete_google_stories.py`, in the shape of `scripts/cleanup_google_sources.py`: a
dry run by default, `--apply` to delete. It selects `news.story` rows whose `source` starts
with `Google News:`. Before deleting it counts `news.event_story` rows that cite any of them.
If there are any it deletes nothing, prints the event ids and exits non-zero; the remedy is to
run `scripts/cleanup_google_sources.py --apply`, which rejects those stories and repairs their
events, and then run this again. Child rows (`event_story`, `story_person`, `story_entity`,
and the `ingest` row that references a story) go by their existing `ON DELETE CASCADE`.
`news.resolution_cache` rows are left alone: they are keyed by domain, not by story.

How many such stories exist in prod, and whether any event cites one, is **not verified**
(§8).
*Rejected:* deleting them in an Alembic migration. A migration that aborts blocks container
start, which is an outage.

**AF-16 — The decode machinery and its columns go last.** Removed: `news/resolve.py`,
`synthesize/url_resolution.py` and its call and parameters in `synthesize/pipeline.py`,
`link/google_cleanup.py`, `scripts/cleanup_google_sources.py`,
`scripts/delete_google_stories.py` (its job is done), and
`reject_stories_and_repair_events` in `link/event_repair.py` (`repair_drifted_occurred_at`
stays; `scripts/backfill_event_occurred_at.py` uses it). Three settings are removed:
`URL_RESOLVE_PER_RUN`, `URL_RESOLVE_MAX_ATTEMPTS`, `URL_RESOLVE_DELAY_SECONDS`.

A migration drops `news.story.resolved_url`, `resolve_state` (and `ck_story_resolve_state`),
`resolve_attempts` and `outlet`. `public/sources.py` then reads `story.url` and
`story.source` directly. `domain_for_story` takes a URL alone.

### The source-quality gate is removed

**AF-17 — Every feed is trusted; there is no gate.** Removed: `link/source_stage.py`, the
judge and tier code in `news/source_quality.py`, `link/blocked_cleanup.py`,
`scripts/cleanup_blocked_sources.py`, `scripts/backfill_source_domains.py`,
`routers/sources_admin.py`, and the gate's parameters on `run_link_ingest`
(`source_gate_enabled`, `source_judge_model`, `unresolved_tier`). `link/cluster.py` stops
looking up tiers: an event's confidence is the cluster stage's own verdict, with no
downgrade. Existing events keep the confidence they have.

`normalize_domain` and `domain_for_story` stay, because person and organisation resolution
key `news.resolution_cache` on the story's domain. They move out of `source_quality.py` to a
module named for what is left (`news/domain.py`).

Four settings are removed: `SOURCE_GATE_ENABLED`, `SOURCE_JUDGE_MODEL`,
`SOURCE_JUDGE_PROVIDER`, `SOURCE_UNRESOLVED_TIER`, with their entries in `.env.example` and
`llm/offline.py`.

A migration drops `news.source_domain`. It runs after AF-3's seed has read the block
overrides, which the ticket order guarantees (§6).

`scripts/audit_source_roi.py` is read through once: if it depends on the removed tables or
functions it is deleted; if it only reads stories and runs it stays.

**AF-18 — `source_judge` leaves the gateway and stays in the cost history.** The gateway's
`STAGES` becomes `link`, `cluster`, `summarize`, `resolve`, and `validate_stage_configuration`
no longer asks for a `source_judge` route. Past `ingest.llm_call` and `ingest.run_llm_usage`
rows keep `stage = 'source_judge'`, and the two check constraints keep allowing it. The
constraint is therefore the gateway's set plus one retired name; `CLAUDE.md`'s sentence
saying the two lists are the same is amended to say so.
*Rejected:* deleting the history rows to keep the lists identical. It throws away cost
records to save one word in a constraint.

`scripts/verify_provider_capabilities.py` probes JSON compliance with the `source_judge`
prompt. The probe moves to the `link` stage's real prompt and parser, the other stage that
wants a top-level JSON array.

**AF-19 — "Tier-A" stops being a distinction.** Every story is a trade-feed story, so the
attachment short-circuit (`news/attachment_confirm.py`) needs no change: it already treats
every story as Tier-A. Only its wording and the glossary change (§5).

## 5. Glossary and document changes

These land in the ticket named, not before.

| Where | Change | Ticket |
|---|---|---|
| `CONTEXT.md` **Trade feed** | "hard-coded in `news/feeds.py`" becomes: a row an admin manages on the Feeds page; enabled feeds are fetched on every pass. | NEU-2683 |
| `CONTEXT.md` **Google source** | Removed. | NEU-2681 |
| `CONTEXT.md` **Outlet** | Rewritten: the publisher behind a story, which is its feed. No resolution step. | NEU-2687 |
| `CONTEXT.md` **Source-quality gate**, **Effective tier**, **Admin override** | Removed. | NEU-2686 |
| `CONTEXT.md` **Tier-A source** | Rewritten: a trade feed, which is every source of stories; kept only to say why a story may card a beat alone and a TMDB change may not. | NEU-2686 |
| `CONTEXT.md` lines naming `source_judge` as a stage or `link` sub-stage | Removed or reworded. | NEU-2686 |
| `CLAUDE.md` and `AGENTS.md` | Stage list (AF-18), the `feeds(per-film)` wording in the daily chain, `news/` layout line (`FEED_SOURCES`), ADR count and the ADR-0032 line. | the ticket that makes each true |
| ADR-0001 | Status line gains "superseded by ADR-0032". | NEU-2681 |
| ADR-0032 | "Not yet built" is removed from its status. | NEU-2687 |

## 6. Milestones and tickets

Linear project: https://linear.app/neuroticsasquatch/project/bl-admin-managed-feeds-581fe7e8d311
(`P-NEU-123`). The milestone descriptions carry the shared contracts. NEU-2686 is labelled
`planit`: this spec does not map the link-stage blast radius of removing the gate.

- **M1 — Google News stops being fetched.** Backend. Story NEU-2678.
  - **NEU-2681** — Remove Google News fetching (AF-14, AF-13).
  - **NEU-2682** — Delete the historical Google stories (AF-15). Blocked by NEU-2681, so no new ones can
    arrive after the script runs. Its manual step is running the script in prod.
- **M2 — Feeds are managed by an admin.** Story NEU-2679.
  - **NEU-2683** — `news.feed`, the seed, `story.feed_id`, and the fetcher reading it (AF-1 to
    AF-5). Blocked by NEU-2681: both rewrite the fetcher.
  - **NEU-2684** — The admin feeds API (AF-6 to AF-10). Blocked by NEU-2683.
  - **NEU-2685** — The Feeds page, replacing the Sources page (AF-11). Blocked by NEU-2684.
- **M3 — The gate and the decode machinery are removed.** Backend. Story NEU-2680.
  - **NEU-2686** — Remove the source-quality gate (AF-17 to AF-19). Blocked by NEU-2683 (the seed must
    read the block overrides before the table is dropped) and NEU-2685 (the page that calls
    `/admin/sources` must be gone before the router is).
  - **NEU-2687** — Remove the decode machinery and drop the Google columns (AF-16). Blocked by NEU-2682
    (the stories are gone) and NEU-2686 (the gate is the other caller of the decode step and of
    `domain_for_story`'s two-argument form).

## 7. Deploy order

The prod image runs `alembic upgrade head` before uvicorn starts, so a migration applies on
the deploy that carries it. Every ticket is safe to deploy on its own, in the order of its
blockers:

- NEU-2683's migration only adds (a table, a nullable column, an index) and backfills.
- NEU-2686 and NEU-2687 each drop schema in the same deploy that removes the code reading it. During the
  container swap the outgoing process may read a dropped column for a few seconds. NEU-2686 and NEU-2687
  merge when no scheduled run is live. That is a walked manual step and stays one: the deploy
  gate does not enforce it (§9, R1).
- NEU-2685 (frontend) deploys after NEU-2684 is live, and NEU-2686 after NEU-2685's Worker build is live.

## 8. Owed around merge

- **Before NEU-2682's script is applied:** its own dry run in prod gives the two unverified numbers
  (Google stories, events citing them). A read-only prod probe was attempted during the
  interview and blocked by the permission classifier, so nothing here was measured.
- **Before NEU-2683 deploys:** check `news.source_domain` in prod for `admin_override = 'block'` on
  any of the 8 feed domains, so a feed seeded disabled is expected rather than a surprise.
- **After NEU-2686 and NEU-2687 deploy:** remove the retired env vars from Coolify (AF-14, AF-16, AF-17).
  Not required for boot.
- **After NEU-2685 deploys:** add one real feed and disable it again from the page, in prod, as the
  end-to-end check that a feed change needs no deploy.

## 9. Revisions

**2026-12-02, from `/personal:planit NEU-2680`.** M3's two tickets now have their own specs,
`NEU-2686-remove-source-quality-gate.md` and `NEU-2687-remove-redirect-decode.md`, which govern
where they differ from this document.

- **R1 — The schema drops are an exception to ADR-0031's migration rule, and the gate does not
  cover them.** §7 said the deploy gate would enforce "no scheduled run is live". As built, the
  gate refuses the worker's deploy only; the API has no gate and it is the API that runs
  `alembic upgrade head`. `AGENTS.md` also says to remove schema in a later release than the
  code. Decided with Tom: both tickets keep the M3 contract and drop schema in the same deploy,
  merged after a walked check that no run is live. NEU-2687 accepts seconds of failed story
  reads on the outgoing API container.
- **R2 — `scripts/audit_source_roi.py` is deleted in NEU-2687, not NEU-2686** (amends AF-17).
  It does not depend on the gate. It depends on `GOOGLE_SOURCE_PREFIX` and `Story.outlet`.
- **R3 — The admin resolution API keeps `story.outlet`, filled from `story.source`** (adds to
  AF-16). The page reads that field and shows "Unknown outlet" on every trade story today.
- **R4 — `docker-compose.prod.yml` and `docker-compose.worker.yml` lose their two
  `SOURCE_JUDGE_*` lines** (adds to AF-17).
- **R5 — `source_judge` stays in `src/` only in `ingest/models.py`** (sharpens AF-18): the two
  constraint strings and a comment. Comments elsewhere are reworded.
- **R6 — After NEU-2686, `link/cluster.py` does not call `domain_for_story`.** Its callers are
  the two resolve pipelines (corrects §6's note on NEU-2687).
- §6's note that NEU-2686 is labelled `planit` no longer holds: the label is cleared.
