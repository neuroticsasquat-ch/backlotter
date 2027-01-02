# backlotter — Agent Guide

The backend (FastAPI) is at the repo root; the web app is under `frontend/` — see
[Frontend](#frontend-frontend) below.

## Spec and plan directory

`specs_dir: docs`

## How to work in this repo

**Everything runs inside the Docker container via `task`.** Never run `pytest`, `ruff`, `pyright`, `alembic`, or `python` on the host. Source is bind-mounted; dependencies install from `uv.lock` via `uv sync --locked`, so to change one, edit `pyproject.toml`, run `task deps:lock`, then `task build` (an edit without re-locking fails the build), or use `task deps:add -- <pkg>` and then `task build`. The Taskfile, compose file and hooks follow the shared localdev contract in `~/projects/tbc-localdev-infra/CONVENTIONS.md`.

## Production deployments

Production deploys are **not** triggered by `task` commands. The flow is:

1. Open a PR and merge to `main`.
2. Coolify builds and deploys the new image automatically, unless the merge changes only files its
   [watch paths](#watch-paths) exclude. **Two resources deploy from this repository**, both on
   Auto Deploy and both from the `prod` target: the API, `backlotter-backend`
   (`docker-compose.prod.yml`, uvicorn), and the Prefect worker, `backlotter-worker`
   (`docker-compose.worker.yml`, see [The worker resource](#the-worker-resource)). Both are in
   Coolify project `backlotter`, environment `production`. Match a resource by its UUID, never its
   name: the API is `m23utbof9z9l4jrm74k400io` and the worker `frohfcyncbl7f2frdvzw3jwb`. A rename
   keeps the UUID. The API was `upcoming-movies-backend:main-m23utbof9z9l4jrm74k400io` until
   2026-12-01. Its SigNoz `service.name` is still `upcoming-movies-backend`, set in
   `docker-compose.prod.yml` and independent of the Coolify name.
3. To run a one-off script in production, exec into the running Coolify container and run it there:

   ```bash
   # example: find the container name first
   docker ps --filter "label=coolify.managed=true" --filter "ancestor=upmovies-backend"
   docker exec -it <container> python scripts/backfill_credit_removals.py
   ```

   (Exact container access may vary by Coolify setup; use the Coolify UI or host SSH as needed.)
   A scheduled job's mode is the exception: start it from Prefect, or exec into the
   `backlotter-worker` container instead, never the API's (see
   [Running a job by hand](#running-a-job-by-hand)).

### The deploy gate

A deploy replaces the container every job runs in, so a deploy mid-run kills that run with no
traceback, no finalized row and no down ping. The worker's **pre-deployment command** is
`python -m upmovies.deploy_gate`, with the container set to `backlotter-worker`, from its first
deploy (NEU-2657, ADR-0031 decision 1, `docs/specs/bl-prefect-adoption-project-spec.md` §4.2). **The
API has none.** It carried the same command, with the container `upmovies-backend`, from NEU-2649
while Coolify still started jobs in its container, and the cutover's last step cleared it once no
Coolify scheduled task was left for any backlotter resource (NEU-2661, spec §4.1, §4.16).
**Until then the API keeps its gate**: the cutover disables the last three tasks at its merge and
deletes them only after each has one green run on Prefect, the weekly digest's on the next
Thursday, so a rollback that re-enables them finds the gate still there. Check the API resource's
pre-deployment command in Coolify before relying on either answer below.
The gate exits **1**, logging
`deploy refused: a <kind> run is in flight (<id>)`, while any `ingest.ingest_run` row is live
(`running`, heard from inside `INGEST_STALE_RUN_MINUTES`: the complement of the stale-run
cleanup's rule), and **0** with `no run in flight; the deploy may proceed` otherwise. An error
exits non-zero, so the gate fails closed.

- **A refused deploy is not retried.** Coolify marks it `failed`, keeps the old container running,
  and posts the failure to `#alerts`. That post is the prompt to **redeploy by hand** once the run
  ends; the next merge outside a run also carries the change.
- A backend merge during a run deploys the API and is refused on the worker: the hourly job's few
  minutes each hour (feeds, link and synthesize since NEU-3057), providers from 04:00 UTC, the purge at 07:00, the sweep from 07:30 to about
  09:00 UTC, then the daily job, notify and the digests, usually done by about 11:00 but, when a
  job waits or runs long, until past noon, then the images job at 12:00 for up to an hour.
  Redeploy the worker by hand once the run ends.
- **A run started from an admin trigger is not protected.** `POST /admin/ingest/tmdb`, `feeds`,
  `link` and `synthesize` run their stage inside the API process, and the API has no gate, so a
  merge during such a run ends it (spec §4.13). Its row stays `running`, and refuses the worker's
  deploys until its heartbeat is `INGEST_STALE_RUN_MINUTES` old; the stale-run cleanup cancels it
  later. Start the stage again once the deploy is done.
- A run that died without finalizing refuses deploys until its heartbeat is `INGEST_STALE_RUN_MINUTES` (30) old, and
  the instant between two stages of `daily` has no live row. Both gaps are accepted (ADR-0031).
- Coolify runs the command **in the running container**, so an image that carries a changed gate
  must be deployed before a changed command is set.
- **A rollback that puts a job back on Coolify puts the API's gate back too**, before the task is
  re-enabled: a job in the API's container is ended by the API's next deploy otherwise.

### The worker resource

`backlotter-worker` is a Coolify Docker Compose application of its own, in the project that holds
the API (NEU-2657, spec §4.12, ADR-0031 decision 2): compose file `/docker-compose.worker.yml`, no
domain, *Connect to Predefined Network* on (it reaches the shared `prefect-server` over the
`coolify` network), *Include SOURCE_COMMIT in build* on, the [watch paths](#watch-paths), the
[deploy gate](#the-deploy-gate) as its pre-deployment command, Auto Deploy on. It is one resource
rather than a second service in the API's file because the gate would then refuse the API's
deploys too, for as long as the project lives.

- **It runs** `tini -g -- /app/scripts/backlotter-worker.sh backlotter-jobs`: wait up to 60 s for
  the server's `/health`, run the version guard (`flows.guard`: refuse a server older than the
  installed Prefect), register the deployments (`flows.register`), then become a process worker on
  pool `backlotter-jobs` serving `GET /health` on port 8080, which the compose health check reads.
  Any step that fails exits before a worker starts, and Coolify keeps the old container.
- **Its environment is a second copy of the API's.** `docker-compose.worker.yml` passes every
  variable `docker-compose.prod.yml` passes, with the same expression, plus `PREFECT_API_URL` and
  `PREFECT_API_AUTH_STRING`, less the API's `SERVICE_FQDN_*` routing variable; only
  `OTEL_RESOURCE_ATTRIBUTES` differs, naming `service.name=backlotter-worker`, so job traces in
  SigNoz sit under the worker. `tests/unit/test_worker_compose.py` fails the suite when the files
  drift, so **a variable added to one compose file is added to both**.
- **The test cannot see Coolify.** Production's values live in each resource's Coolify UI, and some
  (`SWEEP_ENABLED`, the `SWEEP_ADMIT_*` tranches, `MAIL_PROVIDER`, every `HEALTHCHECK_*_URL`) exist
  only there: a worker on the compose seeds would run a sweep that admits nothing and reports green.
  The worker's environment was copied from the API's in Coolify's developer view. **A value changed
  later in one resource's UI must be changed in the other's**, then proved equal by value without
  printing one: run this in each container and diff the two outputs.

  ```bash
  python -c "import os,hashlib; [print(k, hashlib.sha256(v.encode()).hexdigest()[:12]) for k, v in sorted(os.environ.items())]"
  ```

  The only lines that may differ are `HOSTNAME`, `OTEL_RESOURCE_ATTRIBUTES`, the two `PREFECT_*`
  variables and Coolify's own per-resource variables. Share the names that differ, never a value or
  a hash of a secret.

### The inference service

`backlotter-ml` is a third Coolify Docker Compose application in the API's project (NEU-3047,
ADR-0035): compose file `/docker-compose.ml.yml`, `ml/Dockerfile` target `prod`, no domain,
*Connect to Predefined Network* on, Auto Deploy on, **no** pre-deployment command (its deploy is
not gated on live runs: the app's client retries a restart). It serves the pre-model steps of
`LINK_ARRANGEMENT=identity>cluster-news` at `http://backlotter-ml:8000`, which is what
`ML_SERVICE_URL` holds in the API's and the worker's UIs. No port, no route, no token, no database,
no secret. Its *Watch paths*, so that only an `ml/` merge deploys it:

```
ml/**
docker-compose.ml.yml
```

The API's and the worker's watch paths gain `!ml/**` and `!docker-compose.ml.yml` (the app image
copies nothing from either), so an `ml/` merge deploys only this resource.

- **The models are on the host**, read-only, under `/data/backlotter-ml/models/`, one directory
  per manifest entry (`news-d8a28954/`, `ranker-people-be61ce9f/`,
  `tagger-gliner-news-archive-18d4fcc5/`). `ml/models.toml` names every file each model loads
  and its SHA-256. **The service refuses to start** when a file is missing or differs, and says
  which on stderr; Coolify keeps the old container. The durable copy is the release
  `models-neu-3047` on the **private** repository `neuroticsasquat-ch/backlotter-models`, not on
  this public one (the classifier's pickled vocabulary holds words from headlines).
  `gh release download models-neu-3047 --repo neuroticsasquat-ch/backlotter-models` fetches the
  nine files; lay them out per the manifest's `dir` fields. `task ml:stage -- --tagger … --news … --ranker …` lays a
  local copy out the same way, under `spike-data/models/`, and verifies it.
- **`GET /health`** answers each model's name, SHA-256 and directory, the cut-off, k, the load
  time and the current and peak memory. From the worker:
  `python -c "import urllib.request; print(urllib.request.urlopen('http://backlotter-ml:8000/health').read().decode())"`.
- **Replacing a model** is a file copy and a manifest change: upload the new files to a new
  release on `backlotter-models`,
  copy them to a new directory beside the old one, change that entry in `ml/models.toml`
  (directory, files, checksums, parameters) in a PR, and merge it. The service deploys from the
  merge and verifies the new files. Rolling back is reverting the PR; the old directory is
  still there. A model that reads a new feature is an `ml/` code change too. Delete an old
  directory only once nothing names it.
- **Measuring it** (D-3047.14): `python scripts/measure_ml_service.py --service
  http://backlotter-ml:8000` in the worker container sends the last 7 days of stories with a
  candidate set to `/score` and writes nothing. It exits 1 under either bar (0.7 stories a
  second, 3,500 MB peak).
- **Memory** is limited to 4 GB in the compose file. The tagger is the heavy model.

### The schema check and the migration rule

The API migrates at start (`alembic upgrade head` in the `prod` command); once jobs run in a worker
of their own, the two deploy separately. So every `python -m upmovies.pipeline_run` mode except
`raise-test-error` first compares `app.alembic_version` with the head the image's `migrations/`
carries (NEU-2656, `src/upmovies/schema_revision.py`, spec §4.3, ADR-0031 decision 7). On any
difference, in either direction, the job logs both revisions, pings its own deadman down with
`the image and the schema disagree: redeploy the worker`, and exits 1, before any configuration
guard and without opening a run row. It is strict: nothing runs on an image that disagrees with the
schema. A database with no `app.alembic_version` passes (the suite's, built by `create_all`). The
deploy gate does not run the check.

- **A migration must leave the previous image's jobs working.** Add first; remove in a later
  release, once the worker has moved. The check stops a job *starting* on a stale image; only this
  rule protects a run already mid-flight when the API migrates.
- **What it costs, accepted.** A migration merged while the worker's deploy is refused stops every
  job until the worker is redeployed, since every job runs on the worker; that job's down ping is
  the alarm, and the hourly job makes it within the hour. A job started in the seconds between a
  worker deploy finishing and the API's migration finishing also refuses.

### Watch paths

A merge that changes nothing the image holds must not deploy: with the gate on, every needless
deploy during a run is a refusal in `#alerts` and a redeploy by hand. **Every backlotter Coolify
resource** that runs the app image (the API and the worker) carries the same *Watch paths*,
under *General → Build & deploy*, one pattern to a line (NEU-2650,
`docs/specs/bl-prefect-adoption-project-spec.md` §4.5; the last two since NEU-3047). The
inference service is the exception: its paths are the opposite ([The inference
service](#the-inference-service)).

```
!frontend/**
!docs/**
!tests/**
!.github/**
!**/*.md
!ml/**
!docker-compose.ml.yml
```

- **Coolify's rule** (`Application::matchPaths`): the last matching pattern wins, and a list of
  only negations matches every file none of them matches. A merge deploys when **any** changed
  file is outside all seven, so `Dockerfile`, `docker-compose.prod.yml`, `pyproject.toml` and
  `uv.lock` still deploy.
- **`!**/*.md` covers the repository root too.** `**` compiles to `.*` and swallows the `/` after
  it, so the pattern is `^.*[^/]*\.md$` and matches `README.md` as well as `docs/x.md`; a separate
  `!*.md` is not needed (read in coolify `v4.6.0` and unchanged through `v4.7.10`).
- **This is an exclude list, on purpose.** A path the image starts to read later, missed here,
  costs at most a needless deploy; an include list that missed it would stop deploying silently.
  The image copies no Markdown today. If `src/` ever holds a `.md` the app reads, add
  `src/**` as a last line **and** `**` as a first one: one include pattern ends the "only
  negations" rule, and every file no line matches would stop deploying.
- **A skipped merge leaves the running image behind `main`.** `SOURCE_COMMIT`, and with it
  `service.version` and the Bugsink release, names the last commit that deployed, not `main`'s tip.
- **Change these lines everywhere at once**: on every resource in the same sitting, and in the
  record in ops `docs/runbooks/monorepo-backlotter.md`.

### The scheduled jobs

Nine jobs run `python -m upmovies.pipeline_run <mode>`, each a separate process with its own
Uptime Kuma push deadman (`HEALTHCHECK_*_URL`, NEU-1582). **Prefect starts all nine, and
[the worker](#the-worker-resource) runs them** (ADR-0031, `docs/specs/bl-prefect-adoption-project-spec.md`
§4.16; the cutover's four stages were NEU-2658 to NEU-2661). Coolify schedules no backlotter job.

- **The table.** `orchestration/flows/deployments.py` holds one row per job: its flow
  (`backlotter-<job>`, deployment `scheduled`, pool `backlotter-jobs`), its arguments, its cron in
  UTC, its timeout, its deadman variable and the job it runs after. **It is the one place in the
  repository a schedule is written**; this file, `CLAUDE.md` and the README name a job and point
  there. The worker registers every row at start (`flows.register`), so a changed row reaches
  Prefect when the worker deploys.
- **The run.** Prefect's scheduler creates a run at the row's cron, and the worker runs
  `opentelemetry-instrument python -m upmovies.pipeline_run <args>` (`orchestration/flows/command.py`)
  in its own container, on its own copy of the environment. A run that starts more than 30 minutes
  late is cancelled as missed, runs nothing and pings nothing, so its deadman fires (spec §4.8).
  A run started by hand is never missed.
- **The wait.** A row with a *runs after* asks Prefect for a run of that flow that is pending,
  running, or scheduled and late, and waits while one exists, **up to 45 minutes**; then it logs a
  warning and runs anyway (spec §4.10, NEU-2655). An upstream that failed, crashed or was missed
  never holds it. Its flow log says how long it waited and for which flow. The wait sees only
  runs Prefect started: a job started any other way is invisible to it.
- **The environment is the worker's.** Every `HEALTHCHECK_*_URL`, the `MAIL_*` settings, the
  sweep's tranches and tuning and every LLM key are read from the worker's Coolify environment, so
  a retune is made in both resources' UIs and proved equal with the hash command in
  [The worker resource](#the-worker-resource).
- **To roll back**, set `BACKLOTTER_SCHEDULES_ACTIVE=false` on the worker and redeploy it, which
  pauses every row at once, then re-enable every job's Coolify task (or re-create it once
  deleted), with the API's gate put back first (see [The deploy gate](#the-deploy-gate)). Moving
  one job back instead is a PR that sets its row `active=False`, with every row that waits for it,
  since a Prefect run behind a Coolify upstream waits for nothing, and changes
  `orchestration/tests/test_deployments.py`, which holds every row active.

| Mode | Runs after (waits up to 45 minutes) | What it does |
|---|---|---|
| `hourly` | — | feeds → link → synthesize, fail-fast: the daily chain's stages without tmdb and without the recheck (AF-13, NEU-3057, ADR-0037) |
| `providers` | — | the D-27 watch-provider poll, then the D-26 release-date poll (released films) and the D-35 video poll (unreleased films) (NEU-1374, NEU-1385, NEU-1532) |
| `purge` | — | removes accounts past their pending-deletion date, accounts never verified within `UNVERIFIED_PURGE_DAYS` (FT-22, NEU-3474), the sign-in attempts of both, every expired session (AM-22, ADR-0030, NEU-2601), and the waitlist within 30 days of its launch notice (WL-15, NEU-3407), then reconciles subscriptions with Stripe (SB-18, NEU-3413), then mails the renewal notices due (SB-20, NEU-3420) |
| `sweep` | —, but scheduled after TMDB's movie export is published | the undated-film sweep (ADR-0013) |
| `images` | — (scheduled at 12:00, after the daily chain's timeout) | stores every image the catalog names, at every size, in the image host's bucket (IM-1, ADR-0036, NEU-3106) |
| `daily` | `sweep` | tmdb → feeds → link (with the recheck) → synthesize, fail-fast |
| `notify` | `daily` | the M7 decision pass: queues digest rows, sends nothing (D-31, NEU-1379, ADR-0021) |
| `digest daily` | `notify` | the daily digest: one mail per entitled `digest_cadence = daily` user, with the slate on `SLATE_WEEKDAY` (D-33, DC-2, NEU-1381/1462) |
| `digest weekly` | `notify`, weekly on `SLATE_WEEKDAY` | the weekly digest with the "your slate" section, for `weekly` users — the default — and for a free account that stored `daily` (D-33, FT-11, NEU-1381, NEU-3477) |

**The images job** (NEU-3106, ADR-0036, spec §6) waits for no other job and none waits for it.
It lists the bucket, downloads what the catalog names and the bucket lacks, and writes the file
under the image host's key and content type. Specific to it:

- **It refuses to start without `IMAGES_S3_ENDPOINT`, `IMAGES_ACCESS_KEY_ID` and
  `IMAGES_SECRET_ACCESS_KEY`**: R2's S3 endpoint and a token limited to the one bucket
  (`docs/deploy/image-host.md` §7). Only the worker reads them. It makes no model call and
  sends no mail, so it is in `_NO_MODEL_CALL_MODES`.
- **It downloads from `https://image.tmdb.org/t/p`, a constant of its own** and never
  `TMDB_IMAGE_BASE`, which points at the image host after the switch.
- **A run is bounded**: `IMAGES_RATE_PER_SECOND` (default 10) downloads a second and
  `IMAGES_RUN_BUDGET_MINUTES` (default 60), because a live run holds the worker's deploys. Running
  out of budget is a normal end, not a failure; the next run carries on from the bucket's listing,
  since the bucket is the only record. The first fill is run by hand with a larger budget.
- **It renews, then judges itself** (NEU-3107, IM-3, IM-7). The bucket deletes every file 150 days
  after it was last written, so after storing what is missing the run downloads again each file
  the catalog still names that is older than `IMAGES_RENEW_AFTER_DAYS` (120), oldest first, at most
  `IMAGES_MAX_RENEWALS_PER_RUN` (20000) a run: the first fill comes due on one day, and the cap
  spreads it over about 8, finishing before the 135-day check. A file's age is its last-modified
  time in the bucket, and writing it again is the renewal. An image the catalog no longer names
  is never renewed and expires on its own; nothing here deletes.
- **When it fails, and what to do.** Single files never fail the run: a TMDB `404` is counted and
  skipped, a `429` pauses every download for its `Retry-After`, anything else is retried and then
  counted. The run ends `failed`, with the reason as its error and its Uptime Kuma monitor down,
  in three cases:
  - **It crashes, or cannot list the bucket.** Look at the worker's log and the R2 token
    (`docs/deploy/image-host.md` §7).
  - **Coverage ends under `IMAGES_MIN_COVERAGE`** (the share of wanted files the bucket holds).
    It ships at `0`, which never fails, until the first fill is done. Then set it to `0.99`: the 1%
    allows for files TMDB refuses. The run starts again from the bucket, so look at the detail's
    `not found` and `failed`, and at `budget used up`; if TMDB is the cause, wait, and if the
    budget is the cause, run it by hand with a larger `IMAGES_RUN_BUDGET_MINUTES`.
  - **A file the catalog names is older than `IMAGES_MAX_AGE_DAYS`** (135, 15 days before the
    bucket deletes it). The run is behind on renewals: read the detail's `renewed` and `oldest`.
    If the cap is the limit, run it by hand with a larger `IMAGES_MAX_RENEWALS_PER_RUN` and
    `IMAGES_RUN_BUDGET_MINUTES`; if a file is `not found`, TMDB no longer has it, so its age will
    stand until the bucket deletes it at 150 and coverage takes the loss.

  The next run that ends well brings the monitor back up. Act before 150 days: a file past it is
  gone, and the image host fetches it on the next page view.
- **The run's `detail`** reads `images: wanted <n>, stored <n>, renewed <n>, not found <n>,
  failed <n>, skipped <n>, coverage <start>% -> <end>%, oldest <n> days | none, budget used up |
  within budget`. `wanted` is the catalog's distinct files, `stored` those it lacked, `renewed`
  those it wrote again, `skipped` its distinct paths that are not a `.jpg` or `.png`, `oldest`
  the age of the oldest stored file the catalog names when the run ended (renewals included), and
  the next run's starting coverage is this run's final one.

#### Running a job by hand

- **A whole job, as scheduled:** *Run* on its deployment in the Prefect UI
  (`backlotter-<job>/scheduled`). It waits as a scheduled run does, and later runs see it.
- **Anything else** (a mode with different arguments, a script): `docker exec` into the
  `backlotter-worker` container. A job started there is invisible to every wait.
- **One stage:** the admin triggers (`POST /admin/ingest/tmdb`, `feeds`, `link`, `synthesize`)
  are unchanged. **A run started this way lives in the API process, and the API has no deploy
  gate, so a merge can end it** ([The deploy gate](#the-deploy-gate)).
- **Never start a scheduled job in the API container.** Nothing there protects it from a deploy,
  and no wait sees it (spec §4.13, §4.14).
- The `task` targets in localdev are unchanged.

**A sweep that died partway is rerun by hand, and resumes** (NEU-2651, spec §4.4). Nothing
reruns it: press *Run* on `backlotter-sweep/scheduled` in the Prefect UI, or let the next 07:30
run take it. Never start it in the API container: a run Prefect did not start is invisible to the
daily job's wait (spec §4.13, §4.14). The enumerate phase saves each seed
person's credits as it fetches them (`ingest.sweep_credits_snapshot`), so a rerun inside
`SWEEP_ENUMERATE_REUSE_HOURS` (default `12`) reuses everyone the dead run reached and asks TMDB
only for the rest. The judge loop refetches every candidate the dead run did not admit, so the
two runs' counters differ: films it did admit count as `already_known`. The window is refused
at boot unless it is at least `0` and under `24`: at a day, the next day's sweep would reuse
this one's answers for the people due a walk and skip their weekly walk (ADR-0013, amended
2026-12-01). `0` turns resume off and still writes snapshots.

**The person walk is weekly, staggered** (NEU-2704). Each person is asked on their own day of a
`SWEEP_ENUMERATE_REWALK_DAYS` (default `7`) cycle, about a seventh of the people a day, plus
anyone with no snapshot (a new seed or a new follow); everyone else is read from their
snapshot. So the detail line's `enumerate: N seeds (M reused)` shows most of the set reused on
every run, and `N - M` is the walk's request count. `1` restores the daily walk of everyone.
**New films come from TMDB's daily movie export** instead: the detail line's `export <day>:`
clause reports the ids read, how many were new, fetched, reached and admitted, and the catalog
films whose id left the file and how many a 404 confirmed missing. A diff that fails (a file
not published within two days, a truncated one, or one under the plausibility floors) reads
`export: failed (<why>)`, writes nothing, and leaves the walk running.
`SWEEP_EXPORT_DIFF_ENABLED=false` switches it off. The file is published at about 07:17 UTC,
which is why the sweep runs at 07:30, not 05:00: earlier, the diff reads yesterday's file and
new films arrive a day late. All three are seeded in both compose files, so a retune is a
Coolify edit in both resources' UIs, per the gotcha below.

**The sweep and the daily job** (moved together in stage 3, NEU-2660, because a flow's wait sees
only runs Prefect started):

- **The daily job waits for the sweep.** At 09:00 it waits while a sweep run is in flight, and at
  09:45 it runs anyway. A sweep that overruns 09:45 therefore still overlaps the daily job's link
  stage, and the films it admits after that reach the next day's link pass.
- **The sweep waits for nothing.** Its timeout is its row's 14400 s, carried from Coolify.
- **A worker left on a compose seed runs a sweep that admits nothing and reports green**:
  `SWEEP_ENABLED` and the `SWEEP_ADMIT_*` tranches exist only in the Coolify UI.

**Stage routing** (ADR-0034, NEU-3013; ADR-0012 for the stages that stayed). Which provider and
model answer each model stage:

| Stage | Provider | Model | Effort |
|---|---|---|---|
| link | `deepinfra` | `deepseek-ai/DeepSeek-V4-Flash` | unset |
| cluster | `anthropic` | `claude-opus-5-5` | unset |
| summarize | `anthropic` | `claude-haiku-5-5` | unset |
| resolve | `deepinfra` | `deepseek-ai/DeepSeek-V4-Pro` | unset |

The values (`<STAGE>_PROVIDER`, `<STAGE>_MODEL`, `<STAGE>_EFFORT`, with `SUMMARY_*` for
summarize) and both keys live in **both resources' Coolify UIs**; the compose fallbacks are
seeds. Production's `ANTHROPIC_API_KEY` is from a workspace only backlotter uses, with a $40
monthly spend limit. After any change, `docker exec <container> python
scripts/check_stage_routing.py` in the API container and then the worker's: it prints each
stage's pair and makes one real call per stage, and exits 0 only when all four are ok. Change the
API first, prove it, then the worker. **To roll back**, set `CLUSTER_PROVIDER`, `CLUSTER_MODEL`,
`SUMMARY_PROVIDER` and `SUMMARY_MODEL` back to the DeepInfra pairs (`deepseek-ai/DeepSeek-V4-Pro`
and `deepseek-ai/DeepSeek-V4-Flash`) in both UIs, redeploy both, and run the script again;
`DEEPINFRA_API_KEY` stays set.

**The link stage's rule verdicts** (bl: Rule Verdicts, ADR-0033,
`docs/specs/bl-rule-verdicts-project-spec.md` §4.8–§4.9). `link/rule.py` decides a story
without a model call where it can: a **rule rejection**, a **rule link**, or **undecided**
(`CONTEXT.md`). One setting governs it, `LINK_RULE_REJECT_MODE`, for the reject side:

- **`off`** (the default in code, and the compose seed): the rule does not run. The model decides
  every story and `link_decided_by` is `model`, and no health row is written. A zero-candidate
  rejection is a rule rejection in every mode: `link_decided_by = 'rule'` and
  `link_rule = {"outcome": "reject", "rule": "no-candidates"}`.
- **`shadow`**: the rule runs on every story with a candidate set and its verdict is stored in
  `news.story.link_rule`. The model still decides every story and `link_decided_by` stays
  `model`. A rule that raises is logged and leaves that story's `link_rule` NULL.
- **`on`**: a story the rule rejects skips the model (NEU-2956). It is written as a rule
  rejection: `link_status = rejected`, `link_note = rule-reject:<rule name>`,
  `link_confidence` NULL, `link_decided_by = 'rule'`, and `link_rule` as `decide` returned it.
  Like a zero-candidate rejection it commits before the model call and stays out of
  `StageCounts.processed`, so an outage still fails the run. Undecided stories and rule links
  go to the model as in `shadow`. The health row counts a rule rejection on the rule's side and
  in no agreement figure, since no model judged it.

**There is no link-side setting.** ADR-0033 closed the link side: only the model links a story.
A rule link in `link_rule` is information only. Nothing acts on it, and it never skips the model.

**The audit sample** (NEU-2957, spec §4.9). With the mode `on`, each run still sends a random
`LINK_RULE_AUDIT_RATE` share (default 0.05) of its rule rejections to the model, in the same
batches as the undecided stories and metered under the `link` stage. The rule verdict stands: the
model's answer is stored under `link_rule.audit = {outcome, film_id, note}` and changes no other
column. The health row counts them in `audited` and `audit_agree` (an audit agrees when the model
rejected the story too; one it gave no answer for is not counted). Agreement is read over the
trailing 7 days of health rows, this run's included: under `LINK_RULE_AUDIT_SOFT` (0.97) the run
logs a warning; under `LINK_RULE_AUDIT_HARD` (0.90) it **finalizes `failed`**, which stops the
daily chain and pings the deadman, and keeps doing so until the window recovers. Neither fires
under `LINK_RULE_AUDIT_MIN` (50) audited stories. The window is judged only in `on`, so **a hard
breach is answered by setting the mode back to `shadow`** in both UIs, not by lowering the floor;
a floor of 0 disarms its tier. The breaching rows stay in the window for 7 days, so **flipping back
to `on` sooner fails the next run at once**; wait out the window, or score the shadow period first.
An audit the model gave no answer for is stored with `outcome` null. All four settings are passed
by both compose files.

Each link run with the mode not `off` writes one `ingest.run_rule_verdict_health` row, beside
`run_retrieval_health`: the stories the rule saw, its links, rejections and undecided, and, per
side, how often it agreed with the model. A zero-candidate rejection is not in it (retrieval health
counts those), and the write never fails the run. `scripts/score_rule_shadow.py` scores a shadow
window against the model for the cutover (RV-10: at least 14 consecutive daily runs in shadow
clearing the spec §4.4 bars, with every disagreement adjudicated).

**The flip is an environment change in both resources' Coolify UIs**: `backlotter-worker` runs the
`daily` job's `link` stage, and the API runs the link runs started from `/admin/ingest/link`. Both
compose files pass `LINK_RULE_REJECT_MODE` with a fallback of `off`, which is a seed only (see the
gotcha below). Set it in both UIs, redeploy both, and prove them equal with the hash command in
[The worker resource](#the-worker-resource).

**The link arrangement** (NEU-3047, ADR-0035). `LINK_ARRANGEMENT` is `today` (the default in code,
and the compose seed) or `identity>cluster-news`:

- **`today`**: the link call judges identity and news value at once, and links record
  `link_basis = 'identity+news'`. Nothing calls the inference service.
- **`identity>cluster-news`**: after retrieval, each batch goes to [the inference
  service](#the-inference-service). A story it rejects is a **classifier rejection**:
  `link_status = rejected`, `link_note = news-classifier`, `link_decided_by = 'classifier'`,
  committed before the link call and kept out of `StageCounts.processed`, as a rule rejection is.
  Every scored story keeps `news.story.news_score`. The rest go to the identity link call with
  the ranker's top 2 films, and a link records `link_basis = 'identity'`. A film whose new
  stories include one is clustered with the cluster-news prompt (prompt version `5+news`), which
  judges news value; the cluster stage reads the stories, never the setting. Both cluster
  prompts list no people or organisations for a story they put in an `off_topic` group
  (NEU-3058, from version 5), since that story is dropped.
- **Boot refuses** `identity>cluster-news` with `ML_SERVICE_URL` unset or with
  `LINK_RULE_REJECT_MODE=on`. `shadow` runs beside it. Neither check calls the service.
- **A service outage fails the batch**: three attempts, 20 s and 40 s apart (enough for a
  restart to load its models), then its stories stay `pending` and count as failed, and every
  later batch of that run fails at once without calling; a run with nothing processed finalizes
  `failed`. No fallback.
- **Classifier health.** Each link run under it writes one `ingest.run_classifier_health` row: the
  stories scored, the classifier rejections, the candidates retrieved and offered, the soft flag
  and the model checksums `/health` reported. A share under `LINK_CLASSIFIER_REJECT_WARN_LOW`
  (0.30) or over `LINK_CLASSIFIER_REJECT_WARN_HIGH` (0.80) flags the row and names it in the run's
  detail; at `LINK_CLASSIFIER_REJECT_MAX` (0.95) the run **finalizes `failed`**. Neither fires
  under `LINK_CLASSIFIER_HEALTH_MIN_STORIES` (50) scored stories, counted over the trailing
  window of link runs (see *The hourly job*). **A hard breach is
  recoverable**: once the cause is fixed, put the fault's classifier rejections back to `pending`
  and the next run judges them again. A breach judged over several link runs (its error ends
  `(over the last N link runs)`) started before the run that failed: set `<run id>` below to the
  first run of the fault (from `/admin/runs`, its `run_classifier_health` share) and `<last run
  id>` to the one that failed. For a single run, both are that run:

  ```sql
  UPDATE news.story
     SET link_status = 'pending', link_note = NULL, link_decided_by = NULL,
         linked_at = NULL, news_score = NULL
   WHERE link_decided_by = 'classifier'
     AND linked_at BETWEEN (SELECT started_at FROM ingest.ingest_run WHERE id = '<run id>')
                       AND (SELECT finished_at FROM ingest.ingest_run WHERE id = '<last run id>');
  ```

- **The switch** is an environment change in both resources' UIs: set `LINK_ARRANGEMENT` and
  `ML_SERVICE_URL`, redeploy both, and prove them equal with the hash command in [The worker
  resource](#the-worker-resource). **The rollback** is `LINK_ARRANGEMENT=today` in both, the same
  way. Either is safe with stories linked and not yet clustered.

**The hourly job** waits for no other job and none waits for it. Since NEU-3057 (ADR-0037) it
links, clusters and summarizes the hour's stories, so a story is published within the hour it is
fetched. It overlaps the daily job, and their `link` and `synthesize` stages take turns on one
Postgres advisory lock (`ingest/link_lock.py`): **the daily job waits for it; the hourly job skips
both stages and succeeds** when it is taken, logging `hourly pipeline skips link and synthesize:
another job holds them`. An admin-triggered link or synthesize run does not take the lock, so
start one outside an hourly job's first minutes.

**The recheck.** Before the daily job's link run selects its pending stories, it reopens every
rejection the link call reached (`link_decided_by = 'model'` with a link-call note) or that had
no candidates, inside the recency window, for which retrieval now finds a film created after the
verdict. Never a classifier, rule, cluster-stage or manual rejection. A reopened story goes back
to `pending` with its verdict columns cleared, keeps the old verdict in `news.story.link_reopened`
(`{reopened_at, films, verdict}`), and is judged with the day's other stories; the run's detail
says `reopened N for the recheck`. To list them:

```sql
SELECT url, link_status, link_reopened->'verdict'->>'note' AS was
  FROM news.story WHERE link_reopened IS NOT NULL ORDER BY link_reopened->>'reopened_at' DESC;
```

**The health checks read a trailing window** (NEU-3057). Retrieval and classifier health judge
nothing under 50 stories, and an hourly run holds about 10, so a run under the minimum is judged
with the link runs before it: the newest health rows, until the window holds exactly 50 stories
(the oldest taken in part), inside 24 hours. A breach judged that way ends `(over the last N link
runs)`. **A failed run's row is left out of later windows**, and a run that judged no story is
not judged, so a fixed fault stops failing the hourly job at once and a persisting one fails it
again within a run or two.

As the job that runs most often, it is the first to fail on a bad value in
the worker's environment (the gotchas below) or on a schema the worker's image disagrees with
([the migration rule](#the-schema-check-and-the-migration-rule)).

**`providers`** waits for no other job and none waits for it. It stays out of the daily chain
for the sweep's reasons (a TMDB hiccup in a long catalog pass must not abort feeds, link and
synthesize), and it reads a working set the sweep has already dropped — films *past* their
theatrical release. The `PROVIDER_POLL_*` window is seeded in both compose files and turned in
both resources' UIs, per the gotcha below.

**The `providers` job runs three passes, not one (NEU-1385, NEU-1532).** The watch-provider
poll over the whole scoped set, then the release-date poll over its *released* half and the
video poll over its *unreleased* half (split on `in_play_clause`, so each film is read by
exactly one of the two) — all under the same run row and deadman, so there is no second job
to create and no new environment variable, and `ingest_run.detail` carries `providers:`,
`release dates:` and `videos:` clauses. Consequences worth knowing:

- **It doubles the job's TMDB traffic**, one extra request per film in the set, and the
  passes share this process's one outbound window (see the rate-limiter gotcha below), so the
  job takes roughly twice as long as the providers poll alone. Watch the deadman's grace
  period.
- **The release-date poll cards nothing itself.** It writes `film_release_date_change` rows,
  and the next sweep's release-dates phase cards them — so a US digital date set after release
  reaches the digest a day after the poll sees it. Its first run after NEU-1532 deployed read
  every released in-window film for the first time since each opened: expect a one-time spike
  in `changes`, and the sweep's `past` counter is where dates already gone by when seen land.
- **The first run after deploy cards nothing and that is correct.** Every film's first video
  read is its baseline (ADR-0014) — it records whatever TMDB already holds and stays silent,
  so a catalogue with years of trailers behind it does not empty itself onto the feed. Expect
  a large `recorded` with `0 carded` and a `baselined` that matches the number polled; real
  trailer cards start on the second run. `film.videos_observed_at` is the marker, and it is
  deliberately never reset.
- **A `held` count that jumps to the whole set means the release-date pass stopped writing
  dates (NEU-1538).** The provider pass believes a film's offers only once its US digital date
  is on or before the day (D-1538.1), reading the date from `film_release_date` — so a handful
  `held` a day is pre-orders being ignored as designed, while `held` near `polled` against a
  `first seen` of zero is every film looking undated. Look at the `release dates:` clause and
  the sweep's refresh before suspecting the gate.

**`notify`** (stage 4, NEU-2661, with both digests, so each digest's wait sees its run). Three
things are specific to it:

- **Order matters.** It reads the events the daily chain publishes, so it has to run *after* that
  chain, not beside it: its row runs after the daily job, and waits for it up to 45 minutes. It
  is deliberately not a fifth stage of the chain: the chain is fail-fast,
  and a link-stage outage must not mean nobody hears about the release dates the tmdb stage did
  card.
- **The first run queues nothing, by design.** The window is "published since the last
  *successful* notify run", and on a cold start there is no such run — so the first one
  establishes the watermark and queues nothing rather than queueing the entire back catalogue.
  Schedule it before announcing anything to users, and expect the job's first green tick to
  report `cold start`.
- **This job sends no mail** (ADR-0021, NEU-1470). It decides and writes `queued` digest rows;
  the digest jobs below mail them. So it needs no `MAIL_*` configuration and is exempt from
  the mail guard (`_NO_MODEL_CALL_MODES`), like the sweep and the poll. There is no alert mail
  and no Web Push any more: the digest is the only delivery.

**`digest daily` and `digest weekly`** (NEU-1381; on Prefect since stage 4, NEU-2661) have a
deadman each, `HEALTHCHECK_DIGEST_DAILY_URL` and `HEALTHCHECK_DIGEST_WEEKLY_URL`, because a push
monitor has one interval. They are the jobs that send mail, so they carry the mail
prerequisites, read from the worker's environment:

- **`MAIL_PROVIDER=resend` plus its key and `MAIL_FROM` have to be real** on the worker — with the
  default `noop` provider a run goes green and transmits nothing, which is
  exactly what a staging environment wants and exactly what production must not be left on.
  `PUBLIC_BASE_URL` and `TMDB_IMAGE_BASE` are load-bearing too: a mail carries absolute links
  and absolute image URLs, with no page around them to resolve a relative path against.
  `TMDB_IMAGE_BASE` defaults to `https://images.backlotter.com` in both compose files (NEU-3105,
  ADR-0036), but Coolify keeps the value it first read, so confirm it with `printenv` on the
  worker; the frontend's `VITE_TMDB_IMAGE_BASE` is left unset in Workers Builds for the same reason.
  `MAIL_REPLY_TO` is optional but should be set in prod, since `MAIL_FROM` cannot receive and
  a reply to any mail bounces without it.
- **A `failed` notification row is terminal.** The sender reads only `queued` rows and the
  decision pass will not re-queue them, so rows lost to a provider refusal need a hand-written
  re-queue (`UPDATE app.notification SET status = 'queued' WHERE …`) to go out. The blast radius
  is bounded by `INGEST_CONSECUTIVE_FAILURE_THRESHOLD`: that many consecutive refusals abort the
  send and fail the run, so a dead provider costs that many users rather than the whole backlog,
  and the deadman goes red instead of green.

And specific to their schedule and contents:

- **They run after `notify`, on the same day.** The digest mails the `digest` rows the
  decision pass queued; a digest that ran before it would mail yesterday's. Each row runs after
  `notify` and waits for it up to 45 minutes.
- **The weekly digest must run on `SLATE_WEEKDAY` (DC-2, NEU-1462).** That setting (default
  `thursday`, seeded in both compose files) is the product's one slate day: the
  `digest daily` job reads it and puts the slate after a daily reader's cards on that
  weekday — and mails a daily reader with an empty queue and a non-empty slate, as the weekly
  does. The weekly digest always carries the slate whatever day it runs.
  `tests/unit/test_orchestration_deployments.py::test_the_weekly_digest_runs_on_the_default_slate_weekday`
  holds its row's cron weekday to the code default, so moving the slate day is a change to both
  in one PR. The test cannot see the Coolify UI: a `SLATE_WEEKDAY` set there away from the default
  splits the two again, and daily and weekly readers get their slates on different days. Keep
  the day fixed once chosen: the slate's `new` / `moved` markers look
  back seven days, which is "since the previous slate day" only while the slate runs weekly on
  one weekday.
- **Nothing here has a watermark.** The backlog is the `queued` rows, so a failed run leaves
  exactly what did not go out for the next run, and a first run is not a cold start — it
  mails whatever the notify pass has queued since it was turned on.
- **`digest_cadence = off` rows accumulate.** The decision pass keeps queueing for a user who
  has turned the digest off, and neither digest reads them; switching back to `weekly` gets
  everything since in one mail. Nothing prunes that backlog.
- **`API_BASE_URL` must be the API's public origin (DC-10, NEU-1463).** Every digest carries
  `List-Unsubscribe: <{API_BASE_URL}/digest/unsubscribe/{token}>` plus RFC 8058's one-click
  `List-Unsubscribe-Post`, and a mailbox provider POSTs to that URL from its own servers. Set
  it in the Coolify UI (`https://api.backlotter.com`, no trailing slash) and confirm it with
  `printenv`. Boot validation refuses `MAIL_PROVIDER=resend` on the code default
  (`http://localhost:8000`), but `docker-compose.prod.yml` seeds the prod origin, so in prod
  that guard never fires — a wrong Coolify value is caught by nothing. The route is public,
  answers `404` for an unknown token, and sits on its own `digest_unsubscribe` rate bucket,
  kept wide (`300/300`) because the one-click POSTs arrive from a mailbox provider's few
  shared IPs. The send creates a settings row for a reader it is about to mail who has none —
  the token lives there — so rows appear for weekly readers who never opened their settings.

**The purge** (the first job Prefect started, stage 1, NEU-2658) waits for no other job and none
waits for it. If the schedule stops, nothing is ever purged and only the purge's deadman notices:
the terms' "within 30 days" promise rests on it. Specific to it:

- **It makes no model call**, so it is in `_NO_MODEL_CALL_MODES` and needs no LLM configuration. It
  does need the `MAIL_*` settings, for the renewal notices, and with a `STRIPE_SECRET_KEY` set it
  refuses to start on unusable ones.
  An account being purged is not mailed (ADR-0030); the only deletion mail is the notice sent when
  the owner asks.
- **It refuses to start on an unusable billing configuration** (NEU-3404): `BILLING_ENABLED=true`
  with a `STRIPE_*` setting or `SUPPORT_EMAIL` empty on the worker. No other job checks it. With
  billing off it starts without them, but still needs `STRIPE_SECRET_KEY` for the next point, and skips the
  reconcile and the renewal notices without it.
- **It deletes the account's Stripe customers first** (NEU-3412, NEU-3443), for an account that ever
  had a subscription. If Stripe fails for any of them, or the worker has no `STRIPE_SECRET_KEY`, that
  account is kept and counted as failed, and the next run asks for all of them again. A customer
  already gone is not a failure. Each Checkout makes a new customer, so the `app.subscription` row
  holds the current one and, in `other_stripe_customer_ids`, those of replaced subscriptions and
  undone purchases. **One is missed:** a purchase undone for a billing address outside the US, or
  ended before its event was handled, on an account with no such row yet. The API logs an error
  naming the customer (`will outlive the account`): delete it in Stripe by hand.
- **An account that fails to purge fails the run** and pings the deadman down, but the others,
  and the expired sessions, are still removed. The run's `detail` reads
  `purge: <n> accounts, <u> unverified accounts, <m> sessions, <k> failed`; the logs name the failing account's id.
- **It removes accounts that never verified their address** (FT-22, NEU-3474), after those past
  their date: one created more than `UNVERIFIED_PURGE_DAYS` ago (default 30, set on the worker) that
  is not entitled, has no `app.subscription` row and is not an admin's. Nobody is mailed, since the
  address was never proved. One also pending deletion waits for the date its owner was told
  (ADR-0030). One that verifies while the job is running is kept.
- **It empties the waitlist once**, on the first run more than 29 days after the earliest
  `launch_notice_sent_at` (NEU-3407), because the privacy policy says *within* 30 days and the next
  run would be past them. Every entry goes, mailed or not, and that run's `detail` also has
  `<n> waitlist entries`.
- **A restore wins a race.** The delete re-checks the date, so an owner who restores while the
  job is running keeps the account, and it is counted as neither purged nor failed.
- **Its last steps are the reconcile** (NEU-3413) **and the renewal notices** (NEU-3420), and each
  can fail the run by itself: see [Billing](#billing).

Scripts that need to run in production must be copied into the image. Add `COPY scripts/ scripts/` to the `Dockerfile` for both `dev` and `prod` targets; otherwise the file is only available in local dev via bind-mount.

## Billing

What Stripe knows about a subscription reaches an account's access through one path (NEU-3409,
ADR-0038, `docs/specs/bl-subscription-and-billing-project-spec.md` SB-10 and SB-11):
`POST /billing/webhook`, or the daily reconcile → `billing_service.apply_subscription` →
`app.subscription` → `entitlement_service.recompute` → `app.user.entitled_until`. Nothing else
writes the mirror's status or dates (`renewal_notice_for` is not Stripe's: the renewal notices
write it, and a completed Checkout writes `other_stripe_customer_ids`), and nothing but
`recompute` writes `entitled_until`.

**Setting Stripe up, the test-clock run, going live and rolling back** are
[`docs/deploy/billing.md`](docs/deploy/billing.md), a runbook whose commands are complete as written.

**The settings**, the same on the API and the worker:

| Setting | Default | What it is |
|---|---|---|
| `BILLING_ENABLED` | `false` | whether we sell. Off hides `/subscribe` and refuses a Checkout or portal session; the webhook, the reconcile, the renewal notices and a deletion's refund still work (SB-16). On, the API refuses to boot, and the worker's `purge` to start, with any of the next four or `SUPPORT_EMAIL` empty |
| `STRIPE_SECRET_KEY` | empty | the API key. Its mode, test or live, is the mode of everything below |
| `STRIPE_WEBHOOK_SECRET` | empty | the signing secret of the endpoint in that mode |
| `STRIPE_PRICE_MONTHLY`, `STRIPE_PRICE_ANNUAL` | empty | the two plans' Price IDs in that mode |
| `BILLING_GRACE_DAYS` | `7` | how long access outlives a failed charge. The same week as Stripe's retries |
| `RENEWAL_NOTICE_DAYS_ANNUAL`, `RENEWAL_NOTICE_DAYS_MONTHLY` | `30`, `7` | when a renewal notice goes. Leave the first at 30 |
| `SUPPORT_EMAIL` | empty | the billing mails' reply-to, and the address a renewal notice names |

**What the code assumes of the Stripe account.** Nothing checks these at boot, and each is a step in
the runbook's §1:

| In the dashboard | If it is wrong |
|---|---|
| The terms of service URL is set | every Checkout fails |
| Stripe Tax is on, prices exclude tax | a Checkout can fail, or the price differs from the terms |
| Cards only, no delayed payment method | a purchase we cancel may not be refunded |
| Retries for 1 week, then *Cancel the subscription* | access and the subscription end on different days |
| The trial reminder is on, the renewal email is off | a promised mail is missing, or a notice goes twice |
| The portal cancels at the period's end, switches between the two prices, and cannot pause | a subscriber loses paid time |
| The webhook endpoint is as below | access stops following Stripe, until the daily reconcile |

**What `paid_until` is**, by the subscription's status in Stripe:

| Status | `paid_until` |
|---|---|
| `trialing`, `active` | the end of the current period, cancelled or not, read from the subscription's *item* (`items.data[0].current_period_end`) |
| `past_due` | the first failed charge plus `BILLING_GRACE_DAYS` (7). The time is that of the earliest `invoice.payment_failed` with an `attempt_count` of 1; a retry's failure does not move it. Until that event arrives, the latest invoice's finalization stands in for it |
| `canceled`, `unpaid`, `incomplete`, `incomplete_expired`, `paused` | the moment that status was first seen, never later than the date already there; empty if the subscription never gave access |
| any other | unchanged, with a warning in the log |

A full refund of the latest charge, or a dispute on it, cancels the subscription in Stripe without
proration, so it lands on `canceled`. A partial refund, and one of an older charge, change nothing.

**The webhook:**

- **The signature is the only credential.** No session, no CSRF, no rate-limit bucket. A bad
  signature is a `400` and writes nothing. With `STRIPE_SECRET_KEY` or `STRIPE_WEBHOOK_SECRET`
  empty it answers `503 billing_unconfigured`. It does not look at `BILLING_ENABLED`.
- **An event's payload is never applied.** It names a subscription or a charge, and the handler
  reads that from Stripe again, because events arrive in any order. The one thing taken from an
  event, besides the account a completed Checkout names and its billing country (below), is the time
  of a first `invoice.payment_failed`. The account's row is locked before the read, so
  two events at once cannot leave the older state behind.
- **`app.stripe_event` holds the IDs handled**, committed with what the event changed. A replay is
  a `200` that does nothing. A failure is a `500` that stores no ID, and Stripe retries for three
  days in live mode. To handle an event again by hand, delete its row and resend it from the
  Stripe dashboard.
- **A subscription with no `app.subscription` row is ignored**, with a `200`. A completed Checkout
  is what makes the row.
- **What the endpoint in Stripe must be set to:** the URL `https://api.backlotter.com/billing/webhook`,
  *Snapshot* payloads, the API version the SDK pins (`stripe.api_version`), and these events:
  `checkout.session.completed`, `customer.subscription.created`, `customer.subscription.updated`,
  `customer.subscription.deleted`, `invoice.paid`, `invoice.payment_failed`, `charge.refunded`,
  `charge.dispute.created`. An endpoint on a version older than `2025-03-31.basil` fails every
  invoice event.

**A completed Checkout** (`checkout.session.completed`, NEU-3414) ends in one of four ways, tried in
this order. A mail goes to the account's own address:

| The Checkout | What happens | Mail template |
|---|---|---|
| names no account | the subscription is cancelled, and an error is logged | none |
| gave a billing country other than `US` | the subscription is cancelled, and the account stays as it was | `subscription_us_only` |
| is for an account whose subscription has not ended (read again from Stripe first) | the new subscription is cancelled | `subscription_duplicate` |
| is for any other account, pending deletion or not | the subscription goes on it, in place of an ended one | `subscription_active` |

- **Whose account** is `client_reference_id`'s and nobody else's (NEU-3479, FT-14). The address typed
  in Checkout is never read, and **the webhook never makes an account**.
- **`checkout … names no account` in the log, as an error,** is a Checkout no route of ours opens, or
  an account purged while its Checkout was open (FT-15). The purchase is already undone. The line
  names the Stripe customer, which no purge will delete: delete it in Stripe by hand.
- **A cancelled purchase is refunded if it was charged**, which happens when an account that has
  had its trial buys again.
  Only a payment already settled counts, so the Stripe account must offer cards and no delayed
  method such as bank debit.
- **A subscription that ended before its event was handled** goes to nobody and sends no mail. It is
  logged as an error: look in Stripe for a payment to refund.
- **`subscription_active` carries the purchase confirmation** (NEU-3440): the plan
  and price, the first or next charge, renewal, how to cancel, and the terms link. US auto-renewal law asks
  for it, so its wording is the spec's. It is written once, in `mail/templates/_subscription_summary.txt`
  and `.html`, and its values come from the mirror (`billing_mail._purchase_confirmation`).
- **The mail goes after the commit**, and a failed send is logged as an error and not retried.
  `SUPPORT_EMAIL`, when set, is its reply-to in place of `MAIL_REPLY_TO`.

**Consent in Checkout** (NEU-3440): every Checkout session has a checkbox the buyer must tick to pay.
Its text is ours, the renewal clause and then the terms and privacy links, built by
`billing_service._terms_acceptance` for the plan and for whether there is a trial. Stripe's session
is the only record of the tick. **Stripe requires a terms of service URL in the account's public
details** (dashboard; check it in test mode and in live mode) and refuses every session without one, so
nothing can be sold: `/billing/checkout` answers `503 stripe_unavailable`. Nothing checks it at boot.

**The support address** (NEU-3406, SB-19) is `support@backlotter.com`, a Google Workspace address
that delivers to an inbox a person reads. `/support` gives it, and every billing mail links that page.

- **It is written in four places that move together:** `SUPPORT_EMAIL` in Coolify, on the API and on
  the worker; the frontend constant `SUPPORT_EMAIL` (`frontend/src/lib/support.ts`); the terms
  (`frontend/src/content/legal/terms.md`); and the address in Google Workspace. A test holds the
  terms, and the privacy policy's `privacy@` address, to the constants. Nothing checks the other two.
- **Boot refuses `BILLING_ENABLED=true` with `SUPPORT_EMAIL` empty**, on the API and for the purge.

**Deleting an account** (`DELETE /me`, NEU-3412, SB-13, ADR-0030's amendment) ends its subscription
in the request, before the account goes pending (`billing_service.end_for_deletion`):

- **An active subscription whose current invoice is paid** is cancelled with proration, and the
  credit Stripe works out is refunded to the card, from the latest payment first. Credit left by a
  switch from annual to monthly is part of it. **Any other** (in trial, past due, a renewal not
  charged yet) is cancelled without proration or refund: Stripe would credit time nobody paid for.
- **A Stripe failure is `502 stripe_unavailable`**, and `503 billing_unconfigured` without a key.
  Either way the account is not pending. If the cancellation went through and the refund did not,
  the subscription stays cancelled and **the refund is made only when the owner asks again**, so
  a reported 502 here is one to look up in Stripe.
- **Two marks in Stripe make asking again safe:** the cancelled subscription's
  `cancellation_details.comment` says a refund is owed, and each refund's `account_deletion`
  metadata holds the subscription's ID. Do not edit either by hand.
- **`has no unused time to refund` or `could be refunded` in the log, as an error,** means Stripe's
  final invoice held no credit, or more than its payments had left. The account went pending
  anyway: work out the refund by hand in the dashboard.

**The reconcile** (SB-18, NEU-3413, `billing/reconcile.py`) is a step of the daily `purge` job,
after the accounts and sessions. It reads from Stripe every subscription whose mirror row is not `canceled` or
`incomplete_expired`, and applies it as the webhook does. Without `STRIPE_SECRET_KEY` it is skipped.
The run's `detail` gains `reconcile: <n> checked, <r> repaired, <k> failed`.

- **`reconcile changed the access of <r> account(s) to match Stripe`** fails the run and pings the
  purge's deadman down. The access is already right: what is wrong is that the webhook did not do
  it. The log's `had drifted from Stripe` lines name each account and both dates. Look at the
  endpoint's deliveries in the Stripe dashboard. One harmless cause: Stripe made the change
  seconds before the reconcile read it, and the event arrived just after.
- **A correction that moves nobody's access** (a missed cancellation at the period's end, a paid
  side under a longer comp) is written and does not fail the run.
- **`<k> subscription(s) could not be reconciled`** also fails the run; the others are still
  checked. A `404` for one means the key belongs to another Stripe account or mode than the
  subscription. **Before the key changes from test mode to live, cancel every test subscription**
  and let the webhook hear of it: a row left not ended is a `404`, and a failed run, every day.
  `INGEST_CONSECUTIVE_FAILURE_THRESHOLD` failures in a row that are not `404`s stop the step.
- **`BILLING_GRACE_DAYS` must be the same on the API and the worker.** If not, the webhook and the
  reconcile give a `past_due` account different dates, and each run reports a repair.
- **It does not find a subscription the mirror has never held.**

**The renewal notices** (SB-20 to SB-23, NEU-3420, `billing/renewal_notice.py`) are the purge job's
last step, after the reconcile. They are ours because Stripe's renewal email has one lead time for
both plans; **that email must be off in the Stripe dashboard**, or a subscriber gets two. The
trial's reminder stays Stripe's. Without `STRIPE_SECRET_KEY` the step is skipped. The run's `detail`
gains `renewal notices: <n> sent, <l> late, <k> failed`.

| Plan | The notice goes |
|---|---|
| annual | `RENEWAL_NOTICE_DAYS_ANNUAL` (30) days before. **Leave it at 30**: the states' windows meet on that day alone (SB-21) |
| monthly | `RENEWAL_NOTICE_DAYS_MONTHLY` (7) days before |
| monthly, once a year | at the annual distance and in place of the 7-day one, before the renewal that takes the subscription past another 12 months since `started_at` (SB-22, C.R.S. 6-1-732). Trial days count, so after a trial that is the eleventh renewal and not the twelfth |

- **Days are calendar days in New York**, in the count and in the mail. The mail gives the renewal's
  date as the last day to cancel, with the hour.
- **Only an `active` subscription that will renew gets one**: not one set to cancel, in trial or
  past due, nor an account pending deletion.
- **`app.subscription.renewal_notice_for` is the period end last notified**, so a renewal is notified
  once. To send one again, set it to NULL before the next run.
- **`<l> annual renewal notice(s) went out late`** fails the run. The mail went, after its day: the
  job did not run that day, or the send failed. One harmless cause: a subscriber who had cancelled
  took it back with fewer than 30 days left. A monthly notice is never called late.
- **`<k> renewal notice(s) could not be sent`** also fails the run, and the next run tries again.
  `SUPPORT_EMAIL` empty on the worker fails every one, because the mail must name it. That needs
  billing off with a Stripe key set: with billing on, the purge does not start.
  `INGEST_CONSECUTIVE_FAILURE_THRESHOLD` failures in a row stop the step.
- **The amount is the mirrored `unit_amount`**, the price before tax that the subscriber is on. The
  next reconcile fills it, and `started_at`, on a row from before NEU-3420.

**The launch notice** (SB-17, NEU-3407, `app/services/launch_notice_service.py`) is
`POST /admin/waitlist/launch-notice`: session admin and CSRF, `404 billing_disabled` while
`BILLING_ENABLED=false`, because the mail links `/subscribe` and cannot be recalled. It answers
`{sent, skipped, failed}`. The button is on `/admin/waitlist` (NEU-3410); its confirm step states
`launch_notice_unsent` from `GET /admin/waitlist`, which counts the entries still NULL, those the
send will skip included.

- **`app.waitlist_entry.launch_notice_sent_at` is what keeps an entry from a second mail.** It is
  committed after each entry, so pressing again after a failure, a timeout or a restart mails only
  the entries still NULL. If one of those had in fact gone out, Resend drops the repeat by its
  idempotency key, but only within 24 hours: press again the same day.
- **`skipped`** is an account pending deletion, left NULL because a restored one is still owed the
  mail, or an entitled account, marked without a mail.
- **`failed`** entries are still NULL. Three failures in a row stop the send and count the rest as
  failed: the mail provider is down. An address Resend refuses does not count towards the three; it
  fails on every press, so delete its entry. The logs name each entry by id.
- **The first one marked starts the clock on the whole list**: the purge deletes every entry within
  30 days of it, those who joined later included. So set `WAITLIST_OPEN=false` right after.

**Opening a Stripe page** (NEU-3411). Both routes answer `{url}`, `404 billing_disabled` while
`BILLING_ENABLED=false`, and `503 stripe_unavailable` (which Bugsink gets) when Stripe fails.

- **`POST /billing/checkout`** (`{plan}`) is for a signed-in account with a verified address (NEU-3479,
  FT-13), on the `checkout` rate bucket: `401 auth_required`, then `403 verification_required`, then
  `403 csrf_invalid`. The account's ID and address go on the session, and that ID is how the completed
  purchase finds its account. The 14-day trial is left out for an account that has ever had an
  `app.subscription` row. An account whose subscription has not ended in Stripe gets
  `409 already_subscribed`, even if it no longer gives access (`unpaid`, `paused`).
- **`POST /me/billing/portal`** is not behind `require_entitled()`: a subscriber who has lost
  access needs it most. `404 no_subscription` for an account that has never had one.

`/me`, and every other reply that carries the account, has `subscription`: null, or the mirror row
whatever its status, so an ended one reads `canceled`. `grace_until` is set only while `past_due`.
It has `entitled_until` too (NEU-3416), only so the settings page can show when a comp ends:
whether the account has access is `entitled`.

**The site's side** (NEU-3415). `/subscribe` and `/subscribe/done` are public SSR routes whose
loaders answer 404 while `GET /auth/signup-policy` says `billing_enabled` is false
(`frontend/src/lib/billing-gate.ts`). `/subscribe/done` polls `/me` for the access the webhook
gives, and sends a signed-out reader to `/login?next=%2Fsubscribe%2Fdone`.
`/subscribe` sets the free account beside the subscription (NEU-3485, FT-27), with the follow limit
from the same policy. Only a verified account's plan buttons open Checkout: a visitor's go to
`/signup?next=%2Fsubscribe`, and an unverified account gets the re-send control instead.
**`frontend/src/lib/subscription.ts` repeats three things that live elsewhere**, so change both: the
prices (`PLANS`, the Stripe Price objects), `TRIAL_DAYS` (`billing_service.TRIAL_DAYS`) and the
statuses that mean ended (`_TERMINAL_STATUSES`). The page states the date of the first charge on the
buyer's own calendar (SB-25), and offers no trial to an account that has had a subscription.

**Links to `/subscribe`** (NEU-3417, SB-15). Every slot that offers the waitlist or says there is
nothing to buy shows *Subscribe* instead while `useBillingEnabled()` (`api/signup-policy.ts`) is
true: both account menus, `/login`, `/signup` before a code is entered, and, through
`SubscribeOffer`, the locked features, the at-limit prompt, a free account's follows page
(NEU-3483), its Subscription section in settings and the banner above its My feed (NEU-3484). A slot
an entitled account can see checks that itself. The global feed has no such slot, on purpose. The
banner's dismissal is one `localStorage` key, so it is per browser and for good.

**The settings page's Subscription group** (NEU-3416, SB-14,
`components/settings/SubscriptionSection.tsx`) shows the plan and one date while the subscription
gives access, or else the end of a comp. It offers *Manage subscription* to any account with an
`app.subscription` row, ended or not, and *Subscribe* to one that is not a subscriber. A free
account also gets "Free account: 3 of 5 follows." (NEU-3484). With billing off it renders for a free
account, with the waitlist control as its offer, and for an account with a row, whose *Manage
subscription* then fails, because the portal route refuses.

Every Stripe call goes through `billing/gateway.py`. Tests mock it with respx and the payloads in
`tests/fixtures/stripe/`, whose `webhook.py` signs and delivers an event.

## Commands

| What | Command |
|------|---------|
| Build image | `task build` |
| Start (with --reload) | `task up` |
| Stop | `task down` |
| Shell in container | `task shell` |
| Full test suite | `task test` |
| Unit tests only | `task test:unit` |
| Integration tests | `task test:integration` |
| Orchestration (Prefect) tests | `task test:flows` |
| Lint | `task lint` |
| Format | `task format` |
| Typecheck (app, then `orchestration/`) | `task typecheck` |
| Re-lock Prefect's environment | `task deps:lock:flows` |
| Coverage | `task coverage` |
| Run migrations | `task migrate` |
| New migration | `task makemigration -- "message"` |
| Prod DB refresh (local) | `task db:refresh` |
| Release notes for a tag (host) | `task release-notes -- v0.4.1` |

Before claiming work done: `task test && task lint && task typecheck` must all pass. Run `task format` first (ruff also reformats).

## Architecture

Single-container FastAPI service. Python 3.13, SQLAlchemy 2 (async) + asyncpg, Alembic, Pydantic v2, httpx. Ruff + pyright + pytest. `uv` for package management.

### Layout (`src/upmovies/`)

- `app/` — auth/accounts (models, repos, services, routers)
- `billing/` — the subscription mirror (`app.subscription`), what a Stripe status means for access (`billing_service.py`, see [Billing](#billing)) and the Stripe gateway (`gateway.py`, the one app module that imports `stripe`)
- `catalog/` — Film/TMDB spine (models, TMDB client, upsert, seed grades)
- `news/` — Story ingestion, feeds (`news.feed` rows an admin manages), fetcher
- `ingest/` — run tracking (`IngestRun`), TMDB ingest, sweep
- `public/` — API surfaces: feed (flat + grouped), film detail, calendar, sitemap (an index at `/sitemap.xml`, its files at `?file=<section>-<n>`)
- `routers/` — FastAPI routers (public, admin, auth, etc.)
- `llm/` — LLM gateway, adapters (Anthropic, DeepInfra, DeepSeek), pricing
- `link/` — Story→film linking, retrieval, clustering
- `synthesize/` — Event summarization

DB split into Postgres schemas: `app`, `catalog`, `news`, `ingest`. Tests use `create_all` from models; prod uses Alembic migrations. The suite proves the two agree: `tests/integration/test_migrations.py` builds a scratch DB with `alembic upgrade head`, diffs it against the `create_all` schema, and round-trips the head revision.

### Key patterns

- **Layering:** routers → services → repos → models. Callers own the transaction.
- **Admin auth:** `require_admin` (bearer token, machine-facing) vs `require_current_admin` (session cookie, human-facing).
- **Ingestion:** pipelines take `(session_factory, run_id, …)`, commit per item. Background tasks `asyncio.create_task` with their own session; always finalize as `failed` on crash.
- **LLM gateway:** resolves provider per stage (not per model). Never falls back. Validated at startup — misconfiguration kills the container.
- **Candidate retrieval:** lexical-only (no model call). Squash-fold + tokenization matching. `T=0.5` (NEU-2742), `K=47` with placeholder titles first among tied scores (NEU-2779).

### Terminology (context-sensitive, enforced in code)

- **provenance:** `"story"` or `"catalog"` — where an event was *born*, never mutated when a story attaches later.
- **news_backed:** `EXISTS(event_story)` — whether *any* of a film-day's visible events has a linked story. Deliberately NOT `provenance`.
- **Catalog-sourced event:** created from TMDB field change with no story. Has deterministic summary (`model="deterministic"`) and empty `sources`.
- **Total stage failure:** stage produced nothing at all — the pipeline aborts. Distinguished from partial failure (survivors committed, run succeeds).

## Testing

- Pytest-asyncio in `auto` mode (no `@pytest.mark.asyncio` needed). Session-scoped fixtures.
- HTTP mocking via **respx** — never hit the live network.
- Integration tests use `session` fixture against test DB. Re-read after Core-level upserts with `execution_options={"populate_existing": True}`.
- Running a single integration test file in isolation errors (pytest-asyncio quirk). Run the whole suite or scope to directory.
- Stale container → async-fixture errors: `docker compose restart upmovies-backend`.

## Gotchas

- **`db:refresh` silently reverts migrations.** Restores catalog/news/ingest from prod but leaves `app` alone. Alembic version lives in `app`, so `alembic current` still reads head while tables are gone. Re-apply with `alembic stamp <prod's rev> && task migrate`.
- **Coolify shadows compose fallbacks:** a `${NAME:-default}` in compose is a seed, not a runtime default. After first deploy, Coolify stores the value and edits to the fallback are silent no-ops in prod. Change the value in the Coolify UI and restart — **in both resources' UIs**, the API's and `backlotter-worker`'s, then compare them with the hash command in [The worker resource](#the-worker-resource).
- **Deploy checklist for tuned constants** (T, K, dormancy, `SWEEP_CREDIT_QUARANTINE_HOURS`, `SWEEP_STORY_CONFIRM_DAYS`, the three `SWEEP_SANITY_*`, `SWEEP_ENUMERATE_REUSE_HOURS`, `SWEEP_ENUMERATE_REWALK_DAYS`, `PROVIDER_POLL_MAX_AGE_DAYS`, etc.): change code default → change `docker-compose.prod.yml` and `docker-compose.worker.yml` → edit both resources' Coolify UIs → verify with `printenv` on both running containers.
- **`PROVIDER_POLL_MAX_AGE_DAYS` is two things at once** (D-46, NEU-1417): the provider/video poll's age ceiling **and** the alert window's width, so it sets how long a follow keeps covering a film after release. It went 200 → 365 in code; until the Coolify value is flipped to match, prod runs the 200-day window and indirect followers miss late streaming debuts.
- **`SWEEP_CREDIT_QUARANTINE_HOURS` must stay at least 48h under `SWEEP_EVENT_LOOKBACK_DAYS`
  (NEU-1368, NEU-1401, ADR-0017 D-3).** In hours: 72 against a **120h ceiling** (7 days = 168,
  minus 48). The
  attachment hold has no queue table — the rolling lookback *is* the queue — so a hold that
  reaches the window means every attachment ages out before it is eligible and the credit half
  quietly stops carding. The same setting holds production starts (NEU-3077), so "Shooting has
  started" would stop too. The ceiling sits 48h below the window rather than 1h below it because the
  hold is only ever *observed* at a sweep pass: eligibility falling just after a pass waits for the
  next one, so the **effective hold** runs up to a sweep period past the number configured (48h =
  one daily pass plus one skipped or shifted one; NEU-1372 measured a nominal 72h holding for
  ~94h). `validate_sweep_configuration` refuses the boot for that reason — in `pipeline_run` only,
  not the API, so a bad value in the worker's environment fails the **hourly job** (and its push
  deadman) within the hour rather than taking the site down, and one in the API's alone fails no
  job, since none runs there; its message names the ceiling and the lookback that
  would admit the value. Raising the window means raising `SWEEP_EVENT_LOOKBACK_DAYS` *first*, in
  the same edit of each resource's environment; both are seeded in `docker-compose.prod.yml`. `0` disables the hold and is
  exempt. `SWEEP_CREDIT_DWELL_DAYS` rounds up the same way but is deliberately **not** guarded —
  the removal backfill can re-read what a mis-tuned dwell loses.
- **The three `SWEEP_SANITY_*` refuse `0` (NEU-1370, ADR-0017 D-8).** `MAX_FILMS_PER_DAY=20`,
  `POSTHUMOUS_YEARS=2`, `MIN_AGE_YEARS=3`, all `ge=1` in `config.py` — unlike the two gates
  above, none has a coherent "off": a burst bar of 0 holds every attachment ever made, and a
  zero-year date bar holds every credit of everyone TMDB has a date for. A `0` in the worker's
  environment therefore fails the **hourly job** at boot, not the site. Turning a check off is a code
  change, deliberately.
- **A held attachment is invisible on the feed but visible on `/admin/credit-holds`.** If a
  real beat is missing, check the open holds before reaching for the sweep logs: a
  `deceased` or `implausible_age` hold never clears on its own, and
  `POST /admin/credit-holds/{id}/release` is the only way out other than the change ageing out
  of `SWEEP_EVENT_LOOKBACK_DAYS`. The `holds:` clause on the sweep detail line carries the
  per-pass counts.
- **Rate limiter rollout is three deploys, in order (NEU-1344, spec §5).** `RATE_LIMIT_PUBLIC_ENABLED`
  ships `false` and must stay false until the SSR Worker signs its requests: the site is rendered on
  a Cloudflare Worker, so until then every anonymous visitor reaches the API from a handful of shared
  egress IPs and one bucket throttles all of them at once. (1) Deploy the backend — auth buckets
  live, public bucket inert, `--proxy-headers` on. (2) Set `SSR_ORIGIN_SECRET` in the Coolify UI
  **and** as the frontend Worker's secret of the same name, then deploy the frontend. (3) Only then set
  `RATE_LIMIT_PUBLIC_ENABLED=true` in the Coolify UI and restart. Both are Coolify UI changes, not
  compose edits — the fallbacks in `docker-compose.prod.yml` are seeds, per the gotcha above.
- **The DB pool is per process, and an exhausted one answers 503 (NEU-2271, ADR-0028).**
  `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` / `DB_POOL_TIMEOUT` (10 / 20 / 3 s) size `db.py`'s engine,
  and every `pipeline_run` task is its own process with the same caps. So before raising them,
  check (API + running tasks) × (size + overflow) against Postgres's `max_connections` of 100.
  A checkout that times out answers **503 `overloaded`** with `Retry-After: 5`, not a 500. In
  Bugsink, overload shows up as one warning issue, *DB connection pool exhausted*, with at most
  one event a minute per process. The per-request detail is in the warning log lines. Public
  read routes hand their connection back before building the response (`routers/public.py`
  `_release`). Keep that when adding one.
- **Past `MAX_IN_FLIGHT_REQUESTS` (30, the pool's size, NEU-2291) requests in flight, the API
  sheds with the same 503 (NEU-2285).** `overload.InFlightCap` answers before routing or the DB;
  `/healthz` is exempt so the container stays in rotation during a burst. Bugsink groups it as
  *In-flight request cap reached* (fingerprint `in-flight-cap`), apart from pool exhaustion.
  Raising the cap past a pool's worth (`DB_POOL_SIZE` + `DB_MAX_OVERFLOW`) mostly buys requests
  that queue for a connection and 503 anyway.
- **Turning the public bucket on meters the calendar feed too (NEU-1383).**
  `GET /calendar/{token}.ics` sits in the `public` bucket, and unlike every other route in it the
  callers are not browsers: a subscribed feed is fetched by Google Calendar, Apple and Outlook on
  their own schedules, from *their* shared egress pools rather than the subscriber's device. So
  one bucket can hold many users' calendar clients, and `SSR_ORIGIN_SECRET` does not help — those
  fetchers do not go through the SSR Worker and cannot sign anything. Inert while
  `RATE_LIMIT_PUBLIC_ENABLED=false` (step 3 of the rollout above); when that step comes, check
  `RATE_LIMIT_PUBLIC_*` against how many subscribers a single calendar provider may be polling
  for before assuming the browser-shaped numbers fit.
- **There is no outbound TMDB rate limiter here, and no TMDB credential (NEU-2701).** Every TMDB
  call goes through tmdb-proxy (`TMDB_BASE_URL=http://tmdb-proxy:8000/3`, required, no default),
  which holds the one TMDB credential and the one TMDB budget shared with tvbf: ops ADR-0012, "TMDB
  traffic from the VM goes through one proxy". That supersedes the per-process limiter NEU-1399
  built (its D-1). The proxy queues a request until the budget allows it, and answers 429 with
  `"proxy": true` only once the request has waited past its deadline. The client retries that 429
  within `TMDB_RETRY_MAX_ATTEMPTS`, waiting out an integer `Retry-After` or backing off at
  0.5·2ⁿ s capped at 30 s, and logs it as budget exhaustion, which is an ops matter (the budget or
  the load), not a backlotter bug. A 429 without `"proxy": true` is TMDB throttling the proxy
  itself. **Build production clients with `TMDBClient.from_settings(settings, priority=...)`**:
  it is the one place the base URL, retry budget and lane come from, and
  `tests/unit/ingest/tmdb/test_client.py` fails if a `src/` or `scripts/` call site uses the raw
  constructor. Not to be confused with the *inbound* per-IP limiter in `app/rate_limit.py`. No
  proxy runs locally, so local TMDB calls fail unless `.env` names one you run yourself.
- **Long-running container holds the env it was created with.** After any env change: `docker compose up -d --force-recreate upmovies-backend` and `printenv` to confirm.
- **Migrations:** add model column first (tests get it via `create_all`), then `task makemigration -- "msg"`, review, `task migrate`. Autogenerate never emits `CheckConstraint` — write every `ck_*` by hand, and give any hand-named constraint the same `name=` in the model: the parity test (`tests/integration/test_migrations.py`) compares names, so a mismatch fails `task test`. And a migration must leave the previous image's jobs working: add first, remove in a later release ([the migration rule](#the-schema-check-and-the-migration-rule)).


## Frontend (`frontend/`)

The SSR web app: React Router v8 in framework mode on a Cloudflare Worker, TanStack Query for
server state, Tailwind v4 + Radix/shadcn-style primitives, Sentry SDKs reporting to Bugsink.
Tooling: oxlint, Prettier, `tsc`, Vitest + Testing Library + MSW; pnpm. Its architecture — the
two route trees, signed SSR fetches, error reporting, layout — is in `CLAUDE.md` → *Frontend*.
Its history was imported from the archived `upcoming-movies-frontend` repo (NEU-2236).

- **Everything runs in the `upmovies-frontend` container via `task fe:<x>`.** Do not run `pnpm`,
  `vitest`, `oxlint` or `tsc` on the host; on the host's newer Node about 150 jsdom tests fail.
  Source is bind-mounted (Vite HMR is live); **dependency changes require `task build`**. Add deps
  with `task fe:deps:add -- <pkg>` / `task fe:deps:add-dev -- <pkg>`.
- **Before claiming work done:** `task fe:test`, `task fe:lint`, `task fe:typecheck` green, and
  new or changed files prettier-formatted. oxlint runs at **zero warnings**: unused imports fail.
- **HTTP** (the client-only SPA subtree) goes through `apiFetch<T>(path, init?)`: sends
  `credentials: "include"`, attaches the CSRF header on mutations, throws `ApiError` (with
  `.status`) on non-2xx, tolerates empty bodies. Don't call `fetch` directly. SSR loaders use the
  pure fetchers in `api/public.ts` instead.
- **Server state = TanStack Query**, not local state. Export typed fetchers + hooks from the
  relevant `api/*.ts`, with stable `queryKey`s. The auto-refresh pattern:
  `refetchInterval: (query) => <condition on query.state.data> ? 5000 : false` (see `useRuns`,
  which polls only while a run is `running`).
- **Auth/routing:** `useAuth()` exposes `user` (incl. `is_admin`), `login`/`restore`/`signup`/
  `logout`/`deleteAccount`/`refresh`. Logout and a deletion request sign the tab out through one
  function, `clearSignedInState`: anything new a signed-in reader caches joins it there.
  `RequireAuth` redirects anon → `/login?next=`; `RequireAdmin` (nested inside `RequireAuth`)
  redirects non-admins → `/`. Admin-only nav/UI keys off `user.is_admin`. A page that signs the
  reader out and navigates somewhere of its own must navigate first, with `flushSync: true`, or
  the guard's redirect wins (the delete flow, NEU-2604).
- **A return address (`?next=`) is read only through `safeNext`** (`lib/safe-next.ts`, FT-19),
  and passed on with `withNext`. It mirrors the backend's `verification_service.safe_next`, so
  change both together. Signup carries it into the verification mail, and through `/welcome`,
  where the verification banner's re-send needs it.
- **The deletion grace period is in two places that move together:** the Coolify setting
  `ACCOUNT_DELETION_GRACE_DAYS` (backend, default 14) decides the purge date, and the frontend
  constant `ACCOUNT_DELETION_GRACE_DAYS` (`lib/account-deletion.ts`) is the "14 days" the
  settings page promises (AM-20). Change one, change the other. The date the reader is shown
  always comes from the API.
- **A URL no route serves is `routes/not-found.tsx`**, the `*` route in the public layout
  (NEU-3406). Its loader returns the 404 and does not throw it, so nothing is reported. A
  non-`GET` to such a URL is React Router's own 405, which the root `ErrorBoundary` renders.
- **`/sitemap.xml` is an index** (NEU-3459), and each file it names is
  `/sitemap.xml?file=<section>-<n>`: `pages`, `films`, `people`, `studios` or `franchises`,
  numbered from 1, at most 50,000 URLs each (`SITEMAP_MAX_URLS`). `routes/sitemap.ts` only passes
  the API's answer through. A public page that should be listed is one line in `_STATIC_PATHS`
  (`src/upmovies/public/sitemap.py`), not a frontend change. `scripts/check_sitemap.sh`, run on
  the host, checks the live index and every file it names; given a sitemap saved earlier, it
  compares the two sets of URLs.
- **`/support` has no loader**, so it renders while the API is down. Keep it so.
- **Types mirror the backend response shapes** (e.g. `IngestRun` ↔ `RunOut`). Keep them in sync
  when the API changes.
- **Tests: TDD**, write the failing test first. MSW intercepts all HTTP
  (`onUnhandledFrame: "error"`); override per-test with `server.use(...)`. Auth resolves
  **asynchronously** via the `/me` query: use `findBy*` for content gated on it, and key
  assertions off something that only appears post-auth (e.g. the "Log out" control), or you'll
  get a false pass/fail.
- **Prettier drift:** a few pre-existing files (`AuthContext.*`) are unformatted on `main`. Don't
  reformat unrelated files in a PR; format only what you touch. The `fe-format` pre-commit hook
  checks only the staged files under `frontend/src/`.
- **The image host** (`images.backlotter.com`, NEU-3104, ADR-0036) is a second domain on the same
  Worker: `workers/app.ts` checks the hostname first, and `lib/image-host.ts` answers from the R2
  bucket `backlotter-images` or fetches from TMDB and stores. The bucket and its 150-day lifecycle
  rule are created by hand **before** the merge that binds them, or the deploy fails. Setup,
  rollback and emptying it: [`docs/deploy/image-host.md`](docs/deploy/image-host.md).
- **Local dev:** the app is at `https://app.upmovies.localhost`. The browser calls the API
  same-origin through the dev server's `/api` proxy (`VITE_API_BASE_URL=/api` from
  `.env.development`, proxied to `http://upmovies-backend:8000` on the `proxy` network); SSR
  loaders use `API_BASE_URL` from `frontend/.dev.vars` (copy `.dev.vars.example`). `env.ts`'s
  `https://api.upmovies.localhost` fallback is what the tests use.

## Conventions

- Type hints: `X | None`, `X | Y` (no `Optional`/`Union`). No `from __future__ import annotations`.
- Ruff (line length 100, rules E,F,W,I,B,UP). Use `import x as x` re-export in `__init__.py` to avoid F401.
- Commits: Conventional Commits with a scope and a trailing Linear ID: `feat(auth): add X (NEU-123)`. PR titles same format.
- The scope is the component (`auth`, `mail`, `retrieval`, …) and drives release notes: `cliff.toml` groups `RELEASE_NOTES.md` by it, and scopeless commits fall under "General".
- Release notes: tag first, then `task release-notes -- v0.4.1`. Runs on the **host** (git-cliff needs git history and isn't in the image) — the one documented exception to the container rule. It prepends a section; never rebuild the file wholesale, never call `git-cliff` directly.
- Branch: per ticket using Linear's generated branch name.
