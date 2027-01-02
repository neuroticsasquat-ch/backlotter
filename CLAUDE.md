# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Linear

`linear_initiative: backlotter`
`linear_team: Neuroticsasquatch`
`linear_repos: backlotter`

## Monorepo layout

This is the **backlotter** app monorepo (NEU-2236, renamed from `upcoming-movies-backend`): the
FastAPI backend at the root, unchanged, and the SSR frontend (React Router on a Cloudflare Worker)
under `frontend/`, its history imported from the archived `upcoming-movies-frontend`. One version
and one tag per release, one `cliff.toml`, one compose file, one Taskfile, one pre-commit config.
One `docs/` tree and one set of guides too (NEU-2260): **read [Frontend](#frontend-frontend)
below, and `AGENTS.md` → *Frontend*, before touching `frontend/`.** Every frontend task is
`task fe:<x>` at the root.

## Companion docs — read before working

- **`AGENTS.md`** — operating rules, production/deploy flow, gotchas. Authoritative on process.
- **`CONTEXT.md`** — the domain glossary. Terms there are *enforced in code* (e.g. `provenance` vs
  `news_backed`, "total stage failure" vs partial failure). When naming a concept in code, tests, or
  a PR, use the glossary's term and avoid the listed synonyms.
- **`docs/adr/`** — 39 ADRs covering retrieval, clustering, LLM routing, sweep, feed grouping,
  (0026–0027) the web app, (0028) overload handling, (0029) the entity-page edge cache,
  (0030) account deletion, (0031) Prefect and the deploy gate, (0032) admin-managed feeds,
  (0033) the rule-verdict gate: a rule may reject a story, only the model links one, and
  (0034) stage routing: cluster and summarize on Claude, link and resolve on DeepInfra,
  (0035) `identity>cluster-news`: a classifier rejects first, the link call judges identity,
  the cluster call judges news value, with the models in an inference service, and
  (0036) the image host: our own copies of TMDB's images, each of which expires,
  (0037) the hourly cadence: link and cluster every hour, and the daily run's recheck, and
  (0038) billing: we sell the subscription ourselves, through Stripe, in the US only, and
  (0039) the free account: the account comes first, follows up to a limit, and a subscription
  upgrades it.
  Read the ones touching your area; flag explicitly if your change contradicts one.
- **`docs/specs/NEU-*.md`** — per-ticket specs (`specs_dir: docs`). Implementation work is spec-driven.
  A ticket with a backend and a frontend half may have two specs; the frontend one carries a
  `-frontend` suffix when the names collided. `docs/plans/`, `docs/superpowers/` (the retired
  layout), `docs/deploy/` and `docs/measurements/` hold the older planning docs, versioned since
  NEU-2260.

## Everything runs in the container

Never run `pytest`, `ruff`, `pyright`, `alembic`, or `python` on the host — always via `task`, which
`docker compose exec`s into the backend service. Source is bind-mounted, so uvicorn `--reload` picks
up edits. Dependencies install from `uv.lock` (`uv sync --locked`, into the container's system
Python), so the image runs exactly the set CI tests. To change a dependency, edit `pyproject.toml`,
run `task deps:lock`, then `task build` (or `task deps:add -- <pkg>` / `task deps:add-dev -- <pkg>`,
then `task build`); an edit without re-locking fails the build. The Taskfile, compose file and hooks
follow `~/projects/tbc-localdev-infra/CONVENTIONS.md`.

**Two Python environments, never one** (NEU-2652, ADR-0031 decision 4). Prefect pins a FastAPI older
than the app's, so it is its own uv project, `orchestration/` (its own `pyproject.toml` and
`uv.lock`), synced into **`/opt/prefect-venv`** in the image. `python` is the app's; Prefect is
always called by its full path, `/opt/prefect-venv/bin/prefect`. The app never imports Prefect, and a
flow never imports `upmovies`. `prefect` is pinned exactly to the tag in ops `prefect/Dockerfile` and
follows it, never leads it (Dependabot ignores it). A dependency change there is
`task deps:lock:flows`, then `task build`. Ruff lints `orchestration/` from the root config;
`task typecheck` checks it in a second pyright pass on Prefect's interpreter; `task test` never
collects its tests.

**A third uv project, `ml/`** (NEU-3031, NEU-3047, ADR-0035): Python 3.12, its own `pyproject.toml`
and `uv.lock`, CPU only. `spike_ml` holds the spike's offline commands and the feature code;
`ml_serve` serves the classifier, the GLiNER tagger and the ranker as the inference service
(`POST /score`, `GET /health`), the `backlotter-ml` resource. The app reaches it over HTTP
(`link/ml_client.py`) and never imports an ML library; `ml/` never imports `upmovies`. Its models
are host files pinned by `ml/models.toml`. Its compose service `upmovies-ml` sits behind the `ml`
profile, so `task up` never starts it: `task ml:test`, `task ml:run -- …`, `task ml:stage -- …`,
`task ml:serve`, `task ml:lock` then `task ml:build`. `task test` never collects its tests; CI's
`ml` job runs them.

| What | Command |
|---|---|
| Build / start / stop / restart | `task build` / `task up` / `task down` / `task restart` |
| Add / remove a dependency | `task deps:add -- <pkg>` / `task deps:add-dev -- <pkg>` / `task deps:remove -- <pkg>` |
| Re-lock deps after a `pyproject.toml` edit | `task deps:lock` |
| Re-lock Prefect's environment after an `orchestration/pyproject.toml` edit | `task deps:lock:flows` |
| Shell in container | `task shell` |
| Logs | `task logs` |
| Full suite | `task test` |
| Unit / integration only | `task test:unit` / `task test:integration` |
| Orchestration (Prefect) tests, on `/opt/prefect-venv` | `task test:flows` (`-- -k <name>` to scope) |
| ML project tests / serve locally / re-lock | `task ml:test` / `task ml:serve` / `task ml:lock` |
| Single test | `task test -- tests/unit/path/test_x.py::test_name` (`--` forwards to pytest) |
| Lint / format / format check / typecheck | `task lint` / `task format` / `task format:check` / `task typecheck` |
| Coverage (HTML in `./htmlcov`) | `task coverage` |
| Migrate / new migration | `task migrate` / `task makemigration -- "message"` |
| Release notes for a tag (host) | `task release-notes -- v0.4.1` |
| Create local DBs | `task db:init` |
| Refresh local content from prod | `task db:refresh` |
| Frontend: lint / format / typecheck / test / build | `task fe:lint` / `task fe:format` / `task fe:typecheck` / `task fe:test` / `task fe:build` |
| Throughput bench: prod image up / down (NEU-2286) | `task bench:up` / `task bench:down` (vary with `BENCH_OTEL=0`, `BENCH_SENTRY_DSN=`, `MAX_IN_FLIGHT_REQUESTS=<n>`) |
| Bench load / profile / CPU scale benchmark | `task bench:load -- <args>` / `task bench:profile -- <seconds> [--gil]` / `task bench:cpu` |
| Frontend: Worker deploy dry run / deps | `task fe:deploy-dry-run` / `task fe:deps:add -- <pkg>` (`fe:deps:add-dev`, `fe:deps:remove`) |

`task up` starts both containers: `upmovies-backend` (`https://api.upmovies.localhost`) and
`upmovies-frontend` (`https://app.upmovies.localhost`). The frontend's SSR loaders reach the backend
at `API_BASE_URL` from the gitignored `frontend/.dev.vars` (copy `frontend/.dev.vars.example`).

**Before claiming work done:** `task format`, then `task test && task lint && task typecheck` must all
pass; for a frontend change, `task fe:lint && task fe:typecheck && task fe:test` too. Run the frontend
suite in its container (Node 22, as CI): on the host's newer Node about 150 jsdom tests fail.

**CI** is `.github/workflows/ci.yml`, on the shared workflows (`neuroticsasquat-ch/workflows@v1`).
A `changes` path filter gates `python` (anything outside `frontend/` and `docs/` that is not
root-level Markdown: ruff check, `ruff format --check`, pyright, a single Alembic head, `alembic
upgrade head && alembic check`, pytest, against Postgres 17 set up by `.github/ci/setup.sh` with
`.github/ci/env`), `image` (the same filter: the prod stage builds and doesn't run as root), `js`
(`frontend/`: lint, typecheck, test, build) and `orchestration`
(`orchestration/`, the root `pyproject.toml`/`uv.lock`, `.python-version`: ruff, pyright on
Prefect's interpreter, pytest — written in `ci.yml`, since the shared `python.yml` checks one
environment). A documentation-only change (`docs/**`, a root `*.md`) therefore skips `python` and
`image`, which `ci` passes; Markdown elsewhere, such as a fixture note under `tests/`, still runs
them. `ci` is the one required check. The ruff and pyright scope is set in
`pyproject.toml`, so CI and the tasks run them bare. The exceptions are `orchestration/`'s: the
second `task typecheck` pass and the `orchestration` job name it on the command line, because it
is checked on Prefect's interpreter with its own config. `dependencies.yml` runs the
`updates/dependencies` branch.

## Architecture

Single FastAPI container (Python 3.13, SQLAlchemy 2 async + asyncpg, Alembic, Pydantic v2, httpx,
`uv`). Two entrypoints share the same code:

- **`upmovies.main:app`** — the HTTP service. `create_app()` mounts routers; `lifespan` calls
  `validate_stage_configuration(settings)` (a stage routed at an unpriced/uncredentialed
  `(provider, model)` kills the container at boot, not mid-publish),
  `validate_mail_configuration(settings)`, `validate_rate_limit_configuration(settings)` and
  `validate_billing_configuration(settings)` (`BILLING_ENABLED=true` with a Stripe setting or
  `SUPPORT_EMAIL` empty), cancels runs orphaned by a crash, and opens the one process-wide
  `MailGateway` that `deps.get_mailer` hands to routes.
- **`python -m upmovies.pipeline_run {daily|hourly|sweep|providers|notify|digest {daily|weekly}|purge|images}`**
  — the scheduled jobs, a *separate process* that re-runs the stage and mail validation
  (not the rate-limit one — it serves no HTTP; the billing one for `purge` alone). `daily` = tmdb → feeds →
  link → synthesize, sequential and fail-fast; `hourly` = feeds → link → synthesize, the same stages
  without the daily link run's **recheck**, which reopens rejections whose candidates have gained
  a film (NEU-3057, ADR-0037), the two jobs' link and synthesize runs taking turns on one
  advisory lock (`ingest/link_lock.py`); `sweep` runs as its own
  job ahead of daily and is deliberately **not** in the daily chain (ADR-0013); `providers`
  is the D-27 watch-provider poll, a job of its own for the same reasons; `notify` is M7's
  decision pass (D-31) alone — it queues digest rows and sends nothing, the digest being the only
  delivery (ADR-0021) — scheduled after the daily chain because it reads what that chain
  published; `digest {daily|weekly}` mails each
  user on that cadence the digest rows `notify` queued, with the "your slate" section weekly
  and — daily — on `SLATE_WEEKDAY` (D-33, DC-2), as one job per cadence after `notify`;
  `purge` removes accounts past their pending-deletion date, accounts never verified within
  `UNVERIFIED_PURGE_DAYS` (default 30, NEU-3474) and expired sessions, as its own
  daily job (AM-22, ADR-0030), then runs the **reconcile**: it reads every subscription not ended
  from Stripe, applies it, and fails the run if that changed anyone's access (NEU-3413), then
  mails the **renewal notices** due (NEU-3420). It calls Stripe and makes no model call; `images`
  stores every image the catalog names in the image host's bucket, daily after the digests, within
  a time budget (NEU-3106, ADR-0036). Prefect starts all
  nine on the `backlotter-worker` resource (ADR-0031; cut over by NEU-2658 to NEU-2661), each on
  its row in `orchestration/flows/deployments.py`, the one place a schedule is written; Coolify
  schedules none. `daily` waits for the sweep, `notify` for `daily`, and each digest for
  `notify`, up to 45 minutes; the others wait for no job. The worker's deploys are gated on live
  runs and, once the cutover's last Coolify tasks are deleted, the API's are not, so a run started from an `/admin/ingest/*` trigger, which lives in
  the API process, can be ended by a merge (`AGENTS.md` → *The scheduled jobs*). Each
  pings an Uptime Kuma push deadman (`?status=up` on success, `?status=down&msg=` on
  failure, no start ping — NEU-1582).

### Layout (`src/upmovies/`)

`app/` auth & accounts (models/repos/services) · `billing/` the subscription mirror + Stripe gateway · `catalog/` Film/TMDB spine · `news/` stories, feeds,
events · `ingest/` run tracking + TMDB ingest + `sweep/` · `link/` story→film linking, `retrieval/`,
clustering · `synthesize/` event summarization · `llm/` gateway + provider adapters +
pricing · `mail/` transactional mail: gateway + Resend adapter + Jinja templates · `public/` read
models for feed/film/calendar/sitemap · `routers/` FastAPI routers.

### Cross-cutting patterns

- **Layering:** routers → services → repos → models. Callers own the transaction.
- **Model registration:** `upmovies/models.py` aggregate-imports every model module and `db.py`
  imports it last, so `Base.metadata` is complete (and cross-schema FKs resolve) even for standalone
  scripts. **Register new model modules there.**
- **Postgres schemas:** `app`, `catalog`, `news`, `ingest`. Tests build them with `create_all`; prod
  uses Alembic. Add the model column first (tests pick it up immediately), then generate and review
  the migration. The suite proves the two agree: `tests/integration/test_migrations.py` builds a
  scratch DB with `alembic upgrade head`, diffs its columns/constraints/indexes against the
  `create_all` schema (by name and definition, so a hand-named constraint in a migration needs the
  same `name=` in the model), and round-trips the head revision.
- **Pipelines** take `(session_factory, run_id, …)`, commit per item, and always finalize their run —
  `failed` on crash — because `routers/ingest_admin.py` reuses the same runners.
- **LLM gateway** resolves a provider per *stage* (link, cluster, summarize, resolve), never per
  model, and **never falls back** — answering one stage from another provider would
  misattribute cost and latency. It also binds a stage's optional effort (`LINK_EFFORT` and
  the like, Anthropic only, NEU-3011), so no pipeline passes one. The set is closed:
  `ingest.llm_call` and `ingest.run_llm_usage` check-constrain `stage` to those four plus the retired `source_judge` (NEU-2686), so past rows
  stand, and a new stage needs a migration too.
- **The link stage has two deciders** (bl: Rule Verdicts, ADR-0033). `link/rule.py` reaches a
  **rule verdict** with no model call, and the model reaches a **model verdict**; each story the
  link stage decides records which in `news.story.link_decided_by` (NULL on stories decided
  before NEU-2951, no backfill). Only the model links a story: a rule may reject one, and a rule
  link is stored for information only. `LINK_RULE_REJECT_MODE` (`off | shadow | on`, default
  `off`) is the one mode setting, for the reject side; there is no link-side setting. In `shadow`
  the rule's verdict is stored in `news.story.link_rule` while the model still decides every
  story, and any mode but `off` writes an `ingest.run_rule_verdict_health` row per link run. In
  `on` a random `LINK_RULE_AUDIT_RATE` share of rule rejections still goes to the model as the
  **audit sample** (NEU-2957): the rule verdict stands, the answer lands in `link_rule.audit`,
  and 7-day audit agreement under `LINK_RULE_AUDIT_HARD` fails the run. Modes, the audit and
  the production flip are in `AGENTS.md` → *The scheduled jobs*.
- **`LINK_ARRANGEMENT`** (`today | identity>cluster-news`, default `today`, NEU-3047, ADR-0035)
  adds a third decider. Under `identity>cluster-news` the inference service (`ML_SERVICE_URL`)
  scores each batch before the link call: a story it rejects is a **classifier rejection**
  (`link_decided_by = 'classifier'`, `link_note = news-classifier`), every scored story keeps
  `news.story.news_score`, and the rest go to the identity-only link call with the ranker's top
  2 films. A link records `news.story.link_basis` (`identity` or `identity+news`), and the
  cluster stage uses the cluster-news prompt when a film's new stories include an identity link,
  so it reads the stories, never the setting. Boot refuses it with `ML_SERVICE_URL` unset or
  the reject side `on`. A service failure fails the batch; `ingest.run_classifier_health`
  bands the rejection share (`LINK_CLASSIFIER_*`) and fails the run at 0.95. Details in
  `AGENTS.md` → *The scheduled jobs* and *The inference service*.
- **Rate limiting** is one dependency, `Depends(rate_limit("<bucket>"))` (`app/rate_limit.py`):
  per-IP token buckets, in-process, keyed on `request.client.host` — which is the real caller only
  because both CMDs pass `--proxy-headers`. A request signed with `SSR_ORIGIN_SECRET` names its
  visitor instead. `RATE_LIMIT_ENABLED=false` bypasses everything, which is how the suite runs.
- **Admin auth is two things:** `require_admin` (bearer `ADMIN_TOKEN`, machine-facing) vs
  `require_current_admin` (session cookie + `is_admin`, human-facing UI). `require_csrf` guards
  cookie-authed mutations.

## Testing

- pytest-asyncio in `auto` mode with session-scoped loops — no `@pytest.mark.asyncio`.
- `tests/conftest.py` points `DATABASE_URL` at `TEST_DATABASE_URL`, drops/recreates the four schemas
  per session, and truncates between tests via the `session` fixture.
- HTTP is mocked with **respx**; never hit the live network.
- After Core-level upserts, re-read with `execution_options={"populate_existing": True}`.
- Running a single *integration* test file in isolation errors (pytest-asyncio quirk) — run the whole
  suite or scope to a directory.
- Async-fixture errors usually mean a stale container: restart the backend service.

## Conventions

- Type hints use `X | None` / `X | Y` — no `Optional`/`Union`, no `from __future__ import annotations`.
- Ruff: line length 100, rules `E,F,W,I,B,UP`. Use `import x as x` re-exports in `__init__.py`.
- Commits and PR titles: Conventional Commits with a **scope** and a trailing Linear ID —
  `feat(auth): add X (NEU-123)`. The scope is the component (`auth`, `mail`, `retrieval`, `feed`,
  …), not the Linear project, and it is load-bearing rather than decorative: `cliff.toml` groups
  `RELEASE_NOTES.md` by scope, so a scopeless commit lands under a catch-all "General" heading.
  Branch per ticket using Linear's generated name.
- Release notes: tag the release, then `task release-notes -- v0.4.1`. git-cliff renders only
  user-facing types (`feat`/`fix`/`perf`/`revert`) and **prepends** the new section —
  `RELEASE_NOTES.md` accumulates per-release chunks and is never rebuilt wholesale. This is the
  one task that runs on the host rather than in the container, because git-cliff reads git
  history and tags; don't call `git-cliff` directly.
- The frontend is under `frontend/`; see [Frontend](#frontend-frontend) below.

## Frontend (`frontend/`)

React Router v8 in **framework mode with SSR**, deployed as a Cloudflare Worker (`workers/app.ts`,
`cloudflare.config.ts`, custom domain `backlotter.com`) — not a client-only SPA. `src/routes.ts` declares
the route tree; `src/root.tsx` is the document shell (`Layout`/`App`/`ErrorBoundary`). Paths in this
section are relative to `frontend/`, except that module paths without a `src/` prefix (`routes/…`,
`api/…`, `lib/…`, `pages/…`, `components/…`, `test/…`, `env.ts`) are under `frontend/src/`. Its
working rules (container, conventions, gotchas) are in `AGENTS.md` → *Frontend*.

### Commands

Everything runs in the `upmovies-frontend` container; never run `pnpm`, `vitest`, `oxlint` or `tsc`
on the host.

| Task | Runs |
|---|---|
| `task fe:test` | `vitest run` (`task fe:test -- src/routes/film.test.tsx` to scope to one file) |
| `task fe:lint` | `oxlint src --max-warnings 0` |
| `task fe:typecheck` | `react-router typegen && tsc -b` (typegen must run first — routes use generated `+types/*` imports) |
| `task fe:format` / `task fe:format:check` | `prettier --write` / `prettier --check` (`-- <files>` to scope) |
| `task fe:build` | `react-router build` (SSR + client bundles into `.cloudflare/output`), what `cf deploy` runs |
| `task fe:deploy-dry-run` / `task fe:deploy` | `cf deploy --dry-run` (builds, lists assets and bindings, uploads nothing) / `cf deploy --prebuilt`, the last build (Workers Builds normally deploys) |
| `task fe:shell` / `task fe:logs` | shell in the container / stream its logs |

### Deploy: `cf`, not Wrangler

The Worker is configured in `cloudflare.config.ts` and deployed with `cf`, Cloudflare's CLI, a
devDependency. `@cloudflare/vite-plugin` v2 refuses to build while a `wrangler.json[c]` exists, and
Wrangler cannot deploy what v2 builds, so there is no Wrangler config and no `wrangler` command in
this project. Workers Builds deploys every push to `main` that touches `frontend/`: its build
command builds into `.cloudflare/output`, and its deploy command is `npx cf deploy --prebuilt`, which
uploads that build rather than building again; a non-production branch's is `npx cf workers
versions create --prebuilt`, which uploads a version without deploying it. The global `Env` is inferred from the config's `env` in
`worker-configuration.d.ts`, so a new var needs no type regeneration. Secrets stay out of the config:
`bindings.secret()` would make each one required, failing the deploy while one is unset, and `cf
deploy` keeps the Worker's secrets anyway. Set one with `cf workers secrets update <NAME> --worker
upcoming-movies-frontend --type secret_text` (or the dashboard, type **Secret**).

### Two route trees, two data paths

`src/routes.ts` nests two layouts with different runtime models. Picking the wrong data path for a
route silently reads the wrong environment (a build-time var where a request-time one belongs, or
vice versa):

- **Public SSR routes** (`routes/public-layout.tsx` → `feed`, `calendar`, `film/:ref`, `terms`,
  `privacy`, `support`, plus `robots.txt`/`sitemap.xml`, an index whose child files are
  `/sitemap.xml?file=<section>-<n>`) — server-rendered, unauthenticated. The
  last of them is the catch-all `*` (`routes/not-found.tsx`), a 404 inside the site's shell for any
  address no route in either tree serves. Their loaders call
  the pure `fetch` functions in `api/public.ts`, passing a `baseUrl` read from the Worker env via
  `cloudflareContext` (`lib/load-context.ts`, set per-request in `workers/app.ts`). No credentials.
- **SPA subtree** (`routes/spa-layout.tsx` → `pages/Login`, `pages/Signup`, and the admin pages)
  — client-only. Uses `apiFetch` from `api/client.ts`, whose base URL is the build-time
  `VITE_API_BASE_URL` (`env.ts`), sends `credentials: "include"`, and attaches the CSRF header on
  mutations. Auth guards (`RequireAuth`, `RequireAdmin`) are **layout routes** in `routes.ts`, not
  JSX wrappers around page components.

### SSR requests are signed, browser requests are not

The backend rate-limits public reads per visitor IP (`docs/specs/NEU-1344-rate-limiter.md` §4).
Every SSR fetch leaves Cloudflare from a shared egress IP, so loaders sign their fetches:
`ssrOriginHeaders(env, request)` (`lib/ssr-origin.ts`) returns
`X-Backlotter-Origin: <SSR_ORIGIN_SECRET>` plus `X-Backlotter-Client-IP: <CF-Connecting-IP>`, and
the public fetchers take them as an optional `headers` argument. Browser-side calls to the same
fetchers pass nothing — they already arrive with the visitor's own IP. `sitemap.ts` is the one
unsigned loader: the backend excludes `/sitemap.xml` from the rate-limit bucket (crawlers, cached
upstream), so it has no visitor to key on. It passes the backend's answer through and forwards one
parameter, `file`: `/sitemap.xml` is a sitemap index, and each file it names, of at most 50,000
URLs, is `/sitemap.xml?file=<section>-<n>` (NEU-3459).

A **dedicated header, never `X-Forwarded-For`**: Traefik strips forwarded headers from senders
outside its trusted set and the Worker is not in it, so an `X-Forwarded-For` from here dies at the
hop. `SSR_ORIGIN_SECRET` is an ASCII Worker secret (`cf workers secrets update SSR_ORIGIN_SECRET`),
not a var in `cloudflare.config.ts`; unset, loaders send nothing and the backend falls back to the egress IP.
Deploy order matters — backend first, then this secret + the frontend, then flip
`RATE_LIMIT_PUBLIC_ENABLED=true` in Coolify.

### Edge cache for entity pages

`/film`, `/person`, `/studio` and `/franchise` pages are cached in the Worker's own
`caches.default` for an hour (NEU-2272, ADR-0029, `lib/edge-cache.ts`). The Worker is the origin,
so Cache Rules never see these responses; the Cache API is the only cache there is. The key is the path plus the build SHA, the query string
dropped. Only a `200` for the bare path is stored. A request **bypasses** the cache when it is not
a `GET`, is a `.data` payload, carries `timeline_hint`, or comes from a build whose release is not
a commit SHA (local dev, or a dashboard *Retry build*, which reports `main`): so only the render
without the hint is ever cached. Every entity-path response says what happened in
`X-Backlotter-Cache: HIT | MISS | BYPASS`. **Anything that makes an entity page's document vary per
visitor** (another cookie, a query parameter, a `Set-Cookie`) must join the bypass or the key.

### The image host

The Worker also serves `images.backlotter.com` (NEU-3104, ADR-0036, `lib/image-host.ts`, bucket
`IMAGES` = `backlotter-images`). `workers/app.ts` checks the hostname first, so no page is served on
it and no image on `backlotter.com`. A stored file is returned as it is; one the bucket lacks is
fetched from TMDB, stored through `waitUntil` and returned. A TMDB `404` is passed through, and a
TMDB failure or a non-image answer is an uncached `502`, reported to Bugsink grouped as
`["image-host", <cause>, <status>]`. A failed bucket read or write is reported too, but the image is
still returned when TMDB has it. Setup (the bucket and its lifecycle rule exist before the first deploy), rollback and
emptying: `docs/deploy/image-host.md`.

### SSR-safety invariant

`publicQueryClient` (`routes/public-layout.tsx`) is a module-level `QueryClient` shared across the
public subtree. It's safe under SSR only because the `["me"]` account query never resolves during
the server render pass — the first client paint is always a logged-out render, avoiding a
hydration mismatch. `refetchOnMount: "always"` then refreshes auth state on the client.

Which logged-out render is chosen by the **timeline hint** (NEU-1468,
`docs/adr/0026-timeline-hint-cookie.md`): a `timeline_hint` cookie the browser writes itself when
the account resolves with a verified address, free or entitled, and clears when it resolves
anonymous or unverified, or on logout (ADR-0039). The public layout's loader reads it from the request and hands it down
(`useTimelineHint`), so the server and the first client paint agree; after hydration the live cookie
is read instead. `useFollowAccess()` answers `hinted` while it is set and `/me` is in flight, and
only the home page, the nav and the film page's follow cue (`useShowFollowCue`, NEU-3086) act on
that. It is a prediction, never auth.

Once `/me` answers, the **access state** is `anonymous`, `unverified`, `free` or `ready`
(`components/follow/access.tsx`). `free` and `ready` both follow, and get My feed, My films and the
follows page; `unverified` gets what `anonymous` gets there, and its follow controls open the
"Confirm your email to follow" prompt (`ConfirmEmail.tsx`); an `anonymous` one links to
`/signup?next=`. A `free` account at `user.follow_limit` gets the at-limit prompt from any follow
control, by the cached follow list or on the API's `403 follow_limit_reached`: a control that can
start a follow goes through `useFollowControl` (`FollowLimit.tsx`), not `useToggleFollow`. No
account is locked: only a *feature* is, shown in `LockedPanel` with `SubscribeOffer`.
`RequireEntitled` guards `/me/import` alone.

### Error reporting (Bugsink): three surfaces, one tunnel

Errors go to **Bugsink** (`bugsink.neuroticsasquat.ch`, project `upcoming-movies-frontend`), which
speaks the Sentry protocol — the `@sentry/*` SDKs stay, only the DSNs and upload target point there
(NEU-1594; ops repo `docs/runbooks/bugsink.md`).

- **Browser** (`entry.client.tsx`): `@sentry/react`, `tunnel: SENTRY_TUNNEL_PATH` — envelopes go to
  same-origin `/monitoring` instead of the Bugsink host so ad blockers don't drop them.
- **SSR/Worker** (`workers/app.ts`): `Sentry.withSentry` from `@sentry/cloudflare` wraps the fetch
  handler; DSN comes from the Worker env (`env.SENTRY_DSN`). React Router catches loader and
  render errors itself, so they reach Bugsink only through the `handleError` export in
  `entry.server.tsx`, which skips thrown responses (404s, redirects, the busy 503) and aborted
  requests (NEU-2273). The public routes' ErrorBoundaries report nothing; root's reports what
  reaches it, which no public route lets through.
- **Overload is not an error.** An API 503 `overloaded` (NEU-2271) is `ApiOverloadedError` in
  `api/public.ts`; public loaders run through `busyOnOverload` (`lib/overload.ts`), which turns it
  into a 503 with `Retry-After` that each route's boundary renders as `BusyPage`. Each such route
  exports `headers` (`busyHeaders`), because React Router copies only cookies from a thrown
  response onto the document. Both SDKs' `beforeSend` (`beforeSend` → `dropOverloaded`,
  `lib/sentry.ts`) drop it.
- **A rate-limited visitor is not an error either.** An API 429 (the per-visitor `public`
  bucket, NEU-1344) is `ApiRateLimitedError`; `busyOnOverload` answers it with a 429 carrying the
  API's `retry_after` as `Retry-After`, which `isBusy` also renders as `BusyPage`, and
  `beforeSend` → `dropRateLimited` drops it (NEU-2322). SSR requests are signed, so the 429 is
  one visitor's — in practice a scraper — and a 429 is what makes a well-behaved crawler back off.
- **An unreachable API is an error, grouped.** Any other 502/503/504 (Traefik with the backend out
  of rotation, NEU-2284), or a Cloudflare 520–524 (the origin unreachable, NEU-3044), is
  `ApiUnavailableError`. `busyOnOverload` renders it as the same busy
  503 but reports it itself, through `@sentry/react` (the module is in the browser bundle too;
  both SDKs share one `@sentry/core` scope), because a thrown response never reaches
  `handleError`. `groupUnavailable` in `beforeSend` fingerprints it `["api-unavailable",
  <status>]`, so an outage is at most eight Bugsink issues, not one per URL.
- **Tunnel proxy** (`workers/app.ts` `handleSentryTunnel` + `lib/sentry-tunnel.ts`): the Worker
  forwards `/monitoring` POSTs to `https://<dsn host>/api/<id>/envelope/` after validating the
  envelope's `dsn` against its own, so it can't be used as an open relay. **Must read the body as
  raw bytes** (`arrayBuffer`), not text — session-replay envelopes carry a binary payload and a
  UTF-8 round-trip corrupts it.

Two DSN settings, **both the same Bugsink DSN** — the tunnel drops any envelope whose DSN differs
from the Worker's, so they always move together: `VITE_SENTRY_DSN` (Workers Builds build var,
browser) and `SENTRY_DSN` (a Worker **secret**, `cf workers secrets update SENTRY_DSN`, read at
request time). It is a secret rather than a `cloudflare.config.ts` var so the value lives in Cloudflare and a
deploy doesn't overwrite it.

**Source maps.** With `SENTRY_AUTH_TOKEN` set in the build env, `@sentry/vite-plugin` injects debug
IDs, uploads the maps to `SENTRY_URL` (`SENTRY_ORG` defaults to Bugsink's `bugsinkhasnoorgs`,
`SENTRY_PROJECT` to `upcoming-movies-frontend`) and deletes every `.map` from `.cloudflare/output/`, so none
is deployed. No token → no maps, a build warning, and a successful build. The **release** is the
commit SHA (`VITE_GIT_SHA`, else Workers Builds' `WORKERS_CI_COMMIT_SHA`; `vite.config.ts` also
reads `CF_PAGES_COMMIT_SHA` and Coolify's `SOURCE_COMMIT`, ignoring its `"unknown"`), compiled in as
`__GIT_SHA__` and read by both inits through `lib/sentry.ts`; `environment` is the Vite mode.
Redeploy by merging to `main`, never with the dashboard's *Retry build*: a dashboard-started build
sets `WORKERS_CI_COMMIT_SHA` to the branch name, so the release reads `main` instead of the SHA. Add
`SENTRY_DSN` and `SENTRY_AUTH_TOKEN` in the dashboard as type **Secret**, never Text: a Text value
is not in `cloudflare.config.ts`, so the next deploy deletes it and prints it in the build log.

**Test errors.** `/debug/error` (unlinked, client-only) has a button that throws a
`BrowserTestError`; any URL with `?__test_error=<token>` makes the Worker throw a
`WorkerTestError`, where `<token>` is the `SENTRY_TEST_ERROR_TOKEN` Worker secret (unset → the
Worker trigger is off) (`lib/test-error.ts`). Distinct types, so each lands as its own Bugsink
issue.

### Layout (`src/`)

- `routes/` — SSR route modules (loader + component + meta, co-located tests).
- `pages/` — client-only SPA pages (Login, Signup, admin).
- `api/` — `public.ts` (pure fetchers for SSR loaders), `client.ts` (`apiFetch`/`ApiError`/CSRF for
  the SPA), `types.ts`, one module per authenticated domain (`auth.ts`, `runs.ts`, `feeds.ts`,
  `moderation.ts`) with TanStack Query hooks alongside their fetchers.
- `components/` — `AuthContext.tsx` (`useAuth`), `RequireAuth`/`RequireAdmin` guards, `layout/`
  (header/nav/admin shells), `ui/` (primitives), feature folders (`feed/`, `film/`, `calendar/`,
  `search/`).
- `lib/` — `load-context.ts` (`cloudflareContext`), `sentry.ts`/`sentry-tunnel.ts`/`test-error.ts`,
  formatting/grouping helpers, each with a co-located test.
- `workers/app.ts` — the Worker entrypoint (SSR request handler + Sentry tunnel proxy).
- `env.ts` — build-time `VITE_*` vars for the SPA/client path.
- Path alias `@/` → `src/`.

### Testing (Vitest + RTL + MSW)

- MSW intercepts all HTTP (`onUnhandledFrame: "error"`); override per-test with `server.use(...)`.
  `test/msw/handlers.ts` has defaults, `test/msw/me.ts` builds `/me` responses for auth states.
- **Loaders** (public SSR routes): call the exported `loader` directly with a `RouterContextProvider`
  that has `cloudflareContext` set (`context.set(cloudflareContext, { env: { API_BASE_URL } })`) —
  see `routes/film.test.tsx`.
- **Components**: render with `createRoutesStub` from `react-router` to get router context without a
  full app tree, wrapped in `QueryClientProvider` (`{ retry: false }`) and `AuthProvider` as needed.
- Auth resolves asynchronously via the `/me` query — use `findBy*` and key assertions off
  post-auth-only content (e.g. a "Log out" control), not content present before auth resolves.
