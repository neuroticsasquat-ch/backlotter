# NEU-2686 — Remove the source-quality gate

**Ticket:** NEU-2686 · **Story:** NEU-2680 · **Project spec:**
`bl-admin-managed-feeds-project-spec.md` (AF-17 to AF-19) · **ADR:**
`../adr/0032-feeds-are-admin-managed-rows-and-the-only-trust-decision.md` · **Blocks:** NEU-2687
(`NEU-2687-remove-redirect-decode.md`)

Written by `/personal:planit NEU-2680` on 2026-12-02. The project spec says what is removed.
This file maps where, settles what the ticket left open, and corrects the ticket where the
shipped code disagrees with it. Where this file and the ticket's Definition of done differ,
this file governs.

## Problem

Every link run passes its stories through a source-quality gate: it resolves each story's
publisher domain, has the `source_judge` LLM stage tier any domain it has not seen, drops
stories from admin-blocked domains, and lets clustering downgrade a new event to `rumored`
when its best source is low-tier. Since M2 every story comes from a feed an admin enabled, so
the gate judges a handful of hand-picked domains, and its block lever duplicates disabling a
feed.

The project spec left three things unmapped: which branches of `link/cluster.py` change,
which tests change, and whether the provider-capability probe can be rebuilt on the `link`
prompt. All three are answered below from the code as it stands after NEU-2685.

## Decisions

**D-2686.1 — The gate is deleted, not switched off.** No flag survives. The files below are
the whole surface; nothing else in `src/` or `scripts/` reads the gate.

Deleted outright:

| Path | Note |
|---|---|
| `src/upmovies/link/source_stage.py` | the sub-stage and `backfill_source_domains` |
| `src/upmovies/link/blocked_cleanup.py` | |
| `src/upmovies/news/source_quality.py` | two functions move first, D-2686.3 |
| `src/upmovies/routers/sources_admin.py` | and its import (`main.py:42`) and mount (`main.py:149`) |
| `scripts/cleanup_blocked_sources.py`, `scripts/backfill_source_domains.py` | |
| `SourceDomain` in `src/upmovies/news/models.py` | model first, then the migration (D-2686.6) |

`link/event_repair.py` is not touched. `reject_stories_and_repair_events` loses one of its two
callers here and keeps `link/google_cleanup.py` until NEU-2687.

`scripts/audit_source_roi.py` is not touched either. The project spec asked for it to be read
through in this ticket: it does not depend on the gate. It imports
`link.google_cleanup.GOOGLE_SOURCE_PREFIX` and reads `Story.outlet`, both of which NEU-2687
removes, so its deletion is in that spec.

**D-2686.2 — An event's confidence is the cluster stage's verdict.** In `link/cluster.py`:

- the `news.source_quality` import block (`:34-40`) goes, all five names;
- `apply_cluster_decisions` loses `unresolved_tier` (`:799`) and the tier lookup
  (`:816-830`: `domain_by_sid`, `tier_rows`, `_tier_for`);
- the create path (`:1028-1030`) stops calling `downgrade_confidence`; `conf` is what the
  model's group said;
- `cluster_film_events` loses `unresolved_tier` (`:1214`, `:1239`).

After this `cluster.py` does not call `domain_for_story` at all. The downgrade only ever ran
on the create path, so attach, dedup and catalog-attach are unchanged. Existing events keep
the confidence they have; nothing recomputes them.

In `link/pipeline.py`: the `source_stage` import (`:56`), `unresolved_tier` on
`_cluster_stage_sequential` (`:214`, `:239`), the three parameters on `run_link_ingest`
(`unresolved_tier`, `source_gate_enabled`, `source_judge_model`, `:300-305`), the sub-stage
block (`:383-407`) and the `unresolved_tier=` argument (`:444`). `pipeline_run.py` drops the
three arguments (`:232-234`) and its comment says three stages (`:208`). The link run's
`detail` line is unchanged: the gate only ever logged.

Stories rejected in the past keep `link_note = 'source-blocked'`. Nothing reads that note.

**D-2686.3 — `normalize_domain` and `domain_for_story` move to `news/domain.py`,
unchanged.** Person and organisation resolution key `news.resolution_cache` on the story's
domain, so both stay. `domain_for_story` keeps its two-argument form and its
`is_google_news_url` import from `news/resolve.py` in this ticket; NEU-2687 collapses it to a
URL alone when it deletes that module. `_EXTRACT` moves with them. The two importers,
`link/resolve/pipeline.py:102` and `link/resolve/org_pipeline.py:85`, change their import
line and nothing else.

*Rejected:* collapsing to one argument here. It would have this ticket edit two call sites
that read `story.resolved_url`, which is NEU-2687's column to remove.

**D-2686.4 — The gateway offers four stages; the schema allows five names.** `STAGES`
becomes `("link", "cluster", "summarize", "resolve")`, and `stage_providers` and
`stage_models` lose their `source_judge` entry, so `validate_stage_configuration` asks for no
such route. The check constraints `ck_run_llm_usage_stage` and `ck_llm_call_stage` are **not**
changed: past cost rows keep `stage = 'source_judge'`.

Four settings go from `config.py` (`:471-474`): `SOURCE_GATE_ENABLED`, `SOURCE_JUDGE_MODEL`,
`SOURCE_JUDGE_PROVIDER`, `SOURCE_UNRESOLVED_TIER`. With them:

- `llm/offline.py:41`, the `_PROVIDER_ENV` entry;
- `.env.example:40-41`;
- `docker-compose.prod.yml:31-32` and `docker-compose.worker.yml:41-42`, which the ticket
  does not list. Both seed `SOURCE_JUDGE_PROVIDER` and `SOURCE_JUDGE_MODEL`.

`Settings` ignores unknown env vars, so a value left in Coolify does not break boot.

**D-2686.5 — `source_judge` survives in one file.** After this ticket the name appears in
`src/` only in `ingest/models.py`: the two constraint strings and one comment beside them
saying it is a retired stage kept so past rows stand. Every other mention is a comment or
docstring and is reworded so it no longer names the stage:

| Where | What it says now |
|---|---|
| `ingest/models.py:80` (`RunLLMUsage` docstring) | a `link` run writes `link` and `cluster` rows, plus `resolve` when the band was not empty |
| `ingest/runs.py:57-58` | names `resolve` as the unguarded stage instead |
| `llm/gateway.py:4`, `:14`, `:46` | module docstring and the `STAGES` comment; the lazy-build example becomes `resolve` |
| `llm/types.py:64-65` | `link` is the array-shaped stage; the 10/10 to 0-2/10 figure is credited to "the domain-judge prompt, since removed (NEU-2686)" |
| `llm/openai_compat.py:69` | three stages disagree, not four |
| `link/resolve/pipeline.py:111`, `:311` | drop the two comparisons to the gate |

The ticket's own grep (`source_judge|source_stage|SourceDomain|effective_tier|downgrade_confidence|blocked_cleanup`
over `src scripts`) could not pass as it is written, because it allows only the two constraint
strings. The acceptance criterion below allows `ingest/models.py` as a file.

**D-2686.6 — One migration drops `news.source_domain`, in this deploy.** Model first, then
`task makemigration -- "drop news.source_domain"`. `upgrade` is
`op.drop_table("source_domain", schema="news")`. `downgrade` recreates the table empty, with
`ck_source_domain_tier` and `ck_source_domain_override` under those names, so
`test_head_migration_round_trips` passes. The rows are not restored; ADR-0032 already records
that the verdicts are deleted, not archived.

The seed migration `3a35e741e2ad` (NEU-2683) read the block overrides and is an ancestor of
this one, so the order the project spec required holds on any database.
`test_the_feed_migration_seeds_the_trade_feeds_and_points_stories_at_them` inserts into
`news.source_domain` one revision before the seed and then upgrades to head; it keeps passing
with no edit, and now also exercises the drop.

**D-2686.7 — The drop ships with the code, as a recorded exception to ADR-0031's migration
rule.** `AGENTS.md` ("The schema check and the migration rule") says a migration must leave
the previous image's jobs working: add first, remove in a later release. Decided with Tom on
2026-12-02: this ticket keeps the M3 contract instead and drops the table in the same deploy.

Why the exception is safe here:

- The rule exists to protect a run already mid-flight when the API migrates. Only a link run
  reads `news.source_domain`. The API process reads it only through `/admin/sources`, whose
  page NEU-2685 removed.
- A job *starting* on the old worker image after the migration is refused by the schema check
  and pings its deadman down. That is the cost `AGENTS.md` already accepts for any migration.

What it needs: the merge happens when no run is live, as a walked step (below). The project
spec said the deploy gate would enforce that. It does not. The gate refuses the *worker's*
deploy, and it is the API, which has no gate, that runs `alembic upgrade head`.

*Rejected:* a code-only ticket with the `SourceDomain` model left unreferenced and a later
ticket to drop the table. It honours the rule to the letter and adds a ticket to avoid a risk
the walked step already covers.

**D-2686.8 — The capability probe moves to the `link` prompt.** It can be rebuilt as the
ticket states. In `scripts/verify_provider_capabilities.py`, `probe_json_compliance` builds its
request with `build_retrieval_link_request` over a literal batch: transient `Story` objects
(`id`, `source`, `url`, `title`, `raw={"summary": …}`) paired with a `CandidateSet` of
`indexed_film(...)` candidates, the way `tests/unit/link/test_linker.py` builds one. No
database is opened, so the script's "No DB" claim holds. Five stories with two or three
candidates each, at least one story whose right answer is `film: null`, so the model has work
to do.

It is graded by the stage's own rule: a reply is compliant when
`apply_retrieval_link_decisions(raw=text, batch=batch, floor=…)` does not raise, which is
exactly what `link_retrieval_story_batch` records as `parse_ok`. The call mutates the
transient stories, so the batch is rebuilt for each run. `_JUDGE_ITEMS` and the
`news.source_quality` import go.

`tests/fixtures/llm/README.md` keeps its measured table. One sentence is added under it:
probe 3 now runs on the `link` prompt, and the figures above were measured on the domain-judge
prompt before NEU-2686 removed it. The probe is not re-run as part of this ticket; a new
measurement is taken when a provider is next evaluated.

## Tests

Deleted, with the code they test:

- `tests/integration/link/test_source_stage.py`
- `tests/integration/link/test_blocked_cleanup.py`
- `tests/integration/link/test_pipeline_source_gate.py`
- `tests/integration/link/test_cluster_source_gate.py`
- `tests/integration/news/test_source_domain_model.py`
- `tests/integration/news/test_source_quality_db.py`
- `tests/integration/routers/test_sources_admin.py`
- `tests/unit/news/test_source_judge.py`

Moved: `tests/unit/news/test_source_quality_pure.py` becomes `tests/unit/news/test_domain.py`
and keeps its six `normalize_domain` and `domain_for_story` cases. The tier, downgrade and
`collect_domain_samples` cases are deleted.

Edited:

| File | Change |
|---|---|
| `tests/integration/link/test_pipeline_llm_calls.py` | Drop the `SourceDomain` import and seed row, the source-quality branch of `_FakeClient`, and `source_gate_enabled=True`. The first test asserts `sorted(stage) == ["cluster", "link"]`. This is the "no `source_judge` row" test. |
| `tests/integration/link/test_pipeline_providers.py` | The first test covers two stages: drop `_JUDGE`, the `source_judge` marker and reply, the `monkeypatch` on `link.source_stage`, and both gate arguments. Rename it for `link` and `cluster`. |
| `tests/fixtures/gateway.py` | `DEFAULT_ROUTING` loses its two `source_judge_*` keys. |
| `tests/unit/llm/test_gateway.py` | `_GATEWAY_ENV` loses two names; the shared-client test uses `resolve` as its third stage; drop the `provider_for("source_judge")` assertion; `STAGES` is the four. Add: `Gateway.for_stage("source_judge")` raises the unknown-stage error. |
| `tests/unit/test_config.py` | `_PROVIDER_ENV` (`:118`), the default assertion (`:138`) and the parametrize list (`:154`) lose `SOURCE_JUDGE_PROVIDER`. |
| `tests/unit/ingest/test_runs.py` | The unclassified-stage test (`:74-75`) uses `resolve`; the docstring at `:62-64` says so. |

Unchanged on purpose: `tests/integration/ingest/test_llm_call_model.py:104` still inserts a
`source_judge` row, which is the test that the constraint keeps allowing the retired name.
`tests/integration/link/test_pipeline_usage.py` never enabled the gate.

Added:

- In `tests/integration/link/test_cluster.py`: one story, the model's group says
  `confirmed`, the new event's `confidence` is `confirmed`. With the tier table gone there is
  no way to mark a source low, so this is the whole of "no downgrade".
- In `tests/integration/routers/`: `GET /admin/sources` as a session admin returns 404.
- The boot test: `validate_stage_configuration` passes on `DEFAULT_ROUTING` (already covered
  once the fixture loses its two keys; name the test in the PR).

## Documents

- `CONTEXT.md`: **Stage** lists link, cluster, summarize and **resolve** (it never listed
  `resolve`; the count stays four). **Gateway** says one `run_link_ingest` spans link, cluster
  and resolve. **Self-healing stage** loses its `source_judge` sentence. **Source-quality
  gate**, **Effective tier** and **Admin override** are removed, and the "Trust & gating"
  heading with them if nothing is left under it. **Tier-A source** is rewritten per the project
  spec §5, and its `_Avoid_` line no longer explains "trusted" by the gate.
- `CLAUDE.md`: the layout line (`:142`) loses "source gate"; the LLM gateway bullet
  (`:160-163`) lists four stages and says the check constraints allow those four plus the
  retired `source_judge`, so past rows stand, and a new stage still needs a migration.
- `AGENTS.md:428`: the `link/` line loses "source gate".

## Acceptance criteria

- [ ] `grep -rn "source_judge\|source_stage\|SourceDomain\|effective_tier\|downgrade_confidence\|blocked_cleanup\|source_quality" src scripts`
      prints lines from `src/upmovies/ingest/models.py` only.
- [ ] `grep -rn "SOURCE_JUDGE\|SOURCE_GATE\|SOURCE_UNRESOLVED" src scripts .env.example docker-compose*.yml`
      prints nothing.
- [ ] `test_every_call_in_a_link_run_writes_exactly_one_row` passes asserting the stages are
      `cluster` and `link`.
- [ ] The new cluster test shows a created event carries the confidence the model gave.
- [ ] `validate_stage_configuration` passes with no `source_judge` route configured, and
      `Gateway.for_stage("source_judge")` raises.
- [ ] `tests/integration/test_migrations.py` passes: `news.source_domain` is gone, both stage
      check constraints are unchanged, and the head revision round-trips.
- [ ] `GET /admin/sources` returns 404.
- [ ] `python -c "import scripts.verify_provider_capabilities"` succeeds in the container
      (`task shell`), and the script imports nothing from `news.source_quality`.
- [ ] `CONTEXT.md` has no **Source-quality gate**, **Effective tier** or **Admin override**
      entry.
- [ ] `task format`, then `task test && task lint && task typecheck` pass.

## Manual steps

Before the merge, in order. Each is checked, not assumed.

1. **Record what the gate was doing.** Against prod Postgres, read-only:

   ```sql
   SELECT f.name, f.enabled, d.domain, d.llm_tier, d.admin_override
   FROM news.feed f
   LEFT JOIN news.source_domain d
     ON f.url LIKE '%' || d.domain || '/%'
   ORDER BY f.name;
   ```

   Paste the result into the PR. A feed whose domain is `low` is one whose events stop being
   forced to `rumored`; that is the intended change, recorded so it is measured and not
   asserted. **Stop** if any row shows `admin_override = 'block'` with `enabled = true`:
   disable that feed on `/admin/feeds` first, or decide it should be trusted.
2. **No run is live.** `SELECT kind, started_at FROM ingest.ingest_run WHERE status = 'running';`
   returns no row. Merge outside 04:00 to 12:00 UTC and not within ten minutes of the top of
   the hour, when the hourly job runs.
3. Merge. Both the API and the worker deploy. If the worker's deploy is refused in `#alerts`,
   redeploy it by hand once the run ends; until then every job refuses to start.

After the deploy:

4. Remove `SOURCE_GATE_ENABLED`, `SOURCE_JUDGE_MODEL`, `SOURCE_JUDGE_PROVIDER` and
   `SOURCE_UNRESOLVED_TIER` from both Coolify resources, where set. Not needed for boot.
5. After the next daily run: `SELECT stage FROM ingest.run_llm_usage WHERE run_id = '<that link run>';`
   lists no `source_judge`.

## Out of scope

- The redirect decoder, `resolved_url` and the other Google columns: NEU-2687.
- Recomputing the confidence of events downgraded in the past.
- A per-feed trust flag.
- Re-measuring the provider-capability probe.
