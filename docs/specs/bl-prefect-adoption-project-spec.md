# bl: Prefect Adoption — project spec

**Linear project:** bl: Prefect Adoption (P-NEU-121) · initiative backlotter · team Neuroticsasquatch
**Repo:** `backlotter`. Small edits to the `ops` runbooks ride along as ops PRs, named in the tickets that make them.
**Decisions recorded:** [ADR-0031](../adr/0031-prefect-schedules-the-jobs-from-a-worker-and-a-deploy-is-gated-on-live-runs.md); vocabulary in `CONTEXT.md` (*Job*, *Worker*, *Deploy gate*, *Credits snapshot*).
**Written:** 2026-11-30, from the `/projectit` grilling session. **Verified against:** `main` @ 69325cf, tvbf `main` @ 90ad871, and the ops runbooks the same day. Coolify's own database was **not** read (§3.1).
**Ports:** tvbf's adoption (`~/projects/tvbf`: `docs/specs/tvbf-prefect-adoption-project-spec.md`, ADR-0016), which ported ss.fm's (`music-discovery-engine` ADR-0051, ADR-0052). Where this spec says "ported", tvbf's merged code is the starting point.

Every ticket in the project is implemented from this spec plus its milestone's shared
contracts, unless it is labelled `planit`.

## 1. Purpose

On 2026-11-30 the 05:00 UTC sweep died six minutes into its enumerate phase, with 1,250 of
29,712 seed people done. PR #481 had merged at 05:05:32 UTC. Coolify's auto-deploy replaced
the API container, and Coolify runs every job by `docker exec` inside that container. The
run left no traceback, no finalized row and no down ping. It admitted nothing.

Three faults sit behind it:

- **A deploy can end a run.** ADR-0003 accepted that while the longest run was minutes long.
- **Enumerate saves nothing until it has fetched every filmography**, which now takes about
  2.4 hours. A kill at any point loses the whole walk.
- **Schedules and the order between jobs live in the Coolify UI.** The repository cannot see
  them, and the order (sweep, then daily, then notify, then the digests) is held by gaps on a
  clock.

The project makes a deploy unable to end a scheduled run, makes enumerate resumable, and
moves the eight jobs from Coolify Scheduled Tasks to the shared Prefect server as its third
tenant.

## 2. Scope

**In scope**

- A deploy gate: a pre-deployment command that refuses a deploy while any run is live.
- A schema check: a job refuses to start when the database's revision is not its image's head.
- Credits snapshots, so a sweep reuses what an earlier run fetched.
- Narrower Coolify watch paths, so a docs-only merge deploys nothing.
- A worker resource, `backlotter-worker`, on work pool `backlotter-jobs`.
- One Prefect deployment per job, registered from a table in code, with the order in code.
- The cutover of all eight jobs in four stages, and the deletion of their Coolify tasks.
- The docs: `CLAUDE.md`, `AGENTS.md`, `README.md`, the v0.3.0 runbook, and three ops runbooks.

**Done when**

- Coolify shows no scheduled task on any backlotter resource.
- Every job's Kuma monitor has gone green from a run Prefect started.
- A deploy attempted while a run was live has been refused on the box, once for each
  resource, with the old container still running.
- A sweep rerun after an interrupted one has reused the snapshots the first one saved.

**Not in scope**

- A Prefect server for backlotter alone, or any change to the shared server. Ops owns it.
- Any change to what a job does, other than the schema check and the credits snapshots.
- A guard against two runs of one job. There is none today (§4.14).
- Prefect retries, notifications or concurrency limits.
- Splitting the daily job into Prefect tasks.
- Prefect in localdev (§4.15).
- A gate on the API after the cutover, and any change to the admin triggers (§4.13).
- Retrying a refused deploy, or deploying the worker when it falls idle.
- SIGTERM handling in `pipeline_run` (§4.14).
- Walking the seed set incrementally across days. That reopens ADR-0013.
- Tightening the timeouts Coolify holds today (§4.9).
- The outbound TMDB limiter being per process (AGENTS.md, NEU-1399). Unchanged.

## 3. Where things stand (verified 2026-11-30)

### 3.1 What Coolify holds

**Read from `coolify-db` on 2026-12-01** by NEU-2654, which writes the deployments table
(§4.9). Its output is in that ticket's comment. At writing (2026-11-30) this table was
assembled from the ops runbooks and ticket comments, and its timeouts were unread.

One application, `upcoming-movies-backend:main-m23utbof9z9l4jrm74k400io` (ops
`monorepo-backlotter.md`, recorded 2026-11-08): build pack Compose,
`/docker-compose.prod.yml`, Auto Deploy on, watch path the single line `!frontend/**`, no
pre- or post-deployment command. Its compose service is `upmovies-backend`. It migrates in
its `CMD` (`alembic upgrade head && exec opentelemetry-instrument uvicorn …`).

It holds eight scheduled tasks:

| Job | Cron (UTC) | Command (after `opentelemetry-instrument`) | Timeout | Kuma monitor, interval |
| --- | --- | --- | --- | --- |
| hourly | `0 * * * *` | `python -m upmovies.pipeline_run hourly` | 1800 s | `backlotter/hourly`, 70 min |
| providers | `0 4 * * *` | `… providers` | 1800 s | `backlotter/providers`, 25 h |
| sweep | `0 5 * * *` | `… sweep` | 14400 s | `backlotter/sweep`, 25 h |
| purge | `0 7 * * *` | `… purge` | 300 s | a clone of notify's, 25 h |
| daily | `0 9 * * *` | `… daily` | 7200 s | `backlotter/daily`, 25 h |
| notify | `0 10 * * *` | `… notify` | 1800 s | `backlotter/notify`, 25 h |
| digest daily | `30 10 * * *` | `… digest daily` | 1800 s | `backlotter/digest-daily`, 25 h |
| digest weekly | `30 10 * * 4` | `… digest weekly` | 1800 s | `backlotter/digest-weekly`, 8 d |

- Exactly eight tasks, all enabled. The crons and commands are as read; the Kuma column
  is from ops `uptime-kuma-monitors.md`, and purge's monitor from NEU-2601's manual-steps
  comment (2026-11-29). Ops' tables do not list purge yet.
- All eight commands are wrapped in `opentelemetry-instrument`, purge's included.
- **The v0.3.0 runbook and ADR-0003 say the sweep runs at `0 7 * * *`.** It runs at 05:00.
  The runbook's §2 step 4 is stale.
- **The sweep's timeout is 14400 s, not the 36000 the v0.3.0 runbook set on 2026-08-11**
  and called Coolify's maximum. The runbook's §2 step 4 is stale here too.

### 3.2 How a job reports

- `python -m upmovies.pipeline_run <mode>` returns 0 on success, 1 on failure and 2 on a
  usage error (an unknown mode, or `digest` without `daily` or `weekly`).
- Every mode opens `ingest_run` rows through `_run_tracked_stage`: daily opens four in turn
  (`tmdb`, `feeds`, `link`, `synthesize`), and every other job opens one. Kinds are
  check-constrained (`ck_ingest_run_kind`).
- **No mode has an in-flight guard and there are no advisory locks.** Two runs of one job
  can overlap today.
- A deadman is an Uptime Kuma push monitor: `GET <url>?status=up&msg=ok&ping=<ms>` on
  success, `GET <url>?status=down&msg=<at most 250 characters>` on failure, no start ping
  (`_ping`). The parameters replace any query string on the URL. An unset URL is a no-op.
- Every job runs `_clear_stale_runs` before it opens a row, and the API's lifespan runs the
  same cleanup at start. A row is stale when it is `running` and
  `COALESCE(last_progress_at, started_at)` is older than `INGEST_STALE_RUN_MINUTES` (30).
  The sweep's loops tick a heartbeat every 60 seconds (`sweep/phase.py`).
- `finalize_run` is unconditional: a run wrongly cancelled while alive reclaims its status
  when it finishes.
- A crash reports one event to Bugsink tagged `pipeline_mode` (ADR-0025). Under the wrapper,
  each run is one root span, `pipeline_run <argv>`.
- **A process killed from outside reports nothing.** That is the incident.

### 3.3 The sweep's enumerate phase

`src/upmovies/ingest/sweep/enumerate_phase.py`:

1. Loads the seed people (`load_seed_person_ids`: seed-grade people plus everyone followed),
   the followed set, and every known film's TMDB id.
2. `_collect_attachments`: one `/person/{id}/movie_credits` request per seed person. Each
   answer becomes `SeedAttachment` rows (`tmdb_id`, `title`, `person_id`, `role`) **held in a
   list in memory**. A 404 tombstones the person. Nothing else is written.
3. Tallies the attachments, drops known films, and `_judge_candidates`: one `/movie/{id}`
   per candidate, with `upsert_film` and a commit for each admission.

Step 2 is the 2.4 hours (29,712 people at about 208 a minute, from the incident's 1,250 in
six minutes). Step 3 already resumes on its own terms: an admitted film is known on the next
run. The refresh phase re-selects by watermark and resumes too.

### 3.4 The image and tooling

- `Dockerfile`: stages `base`, `dev`, `prod`, on `python:3.13-slim`. One `uv sync` into the
  system Python (`UV_PROJECT_ENVIRONMENT=/usr/local`). `prod` runs as user `upmovies`
  (uid 10001). The image has no `curl` and no `tini`. It copies `src/`, `scripts/`,
  `alembic.ini` and `migrations/`, and nothing from `docs/` or `tests/`.
- The app runs FastAPI 0.165.0. Prefect 3.9.5 pins `fastapi<0.151`.
- Alembic's version table is `app.alembic_version` (`migrations/env.py`).
- `pyproject.toml`: ruff `include` and pyright `include` cover `src` and `tests`;
  `testpaths = ["tests"]`.
- CI is `ci.yml`: a `changes` path filter, then `python`, `image` and `js`, gated by `ci`.
  Dependabot has a `uv` entry at `/` and an `npm` entry at `/frontend`, both targeting
  `updates/dependencies`.
- `docker-compose.prod.yml` passes about 74 variables to one service, most as
  `${NAME:-seed}`. **Coolify reads a seed once and then shadows the file** (AGENTS.md). Several
  values that jobs depend on exist only in the Coolify UI: `SWEEP_ENABLED`, the four
  `SWEEP_ADMIT_*` tranches, `MAIL_PROVIDER` and every `HEALTHCHECK_*_URL`.
- `tests/unit/test_config.py` already pins the prod compose file's seeds to the code defaults.

### 3.5 The shared server (ops `docs/runbooks/prefect-server.md`)

- Prefect 3.9.5: the tag in ops `prefect/Dockerfile` (`prefecthq/prefect:3.9.5-python3.14`)
  is the version every tenant pins to. A worker never runs a newer Prefect than the server.
- A worker reaches it at `PREFECT_API_URL=http://prefect-server:4200/api` with
  `PREFECT_API_AUTH_STRING` set to the server's credential (vault item `prefect-server`)
  and `PREFECT_API_KEY` unset. The worker's resource must be on the `coolify` network.
- Each app has its own work pools, and a worker registers only its own pools' deployments.
- A flow's name is unique across the server. A later tenant prefixes its pool and flow names.
- One heartbeat automation, the server's: a flow run whose heartbeats stop for 540 s is
  marked `Crashed`. No tenant makes an automation.
- A new tenant adds its row to the runbook's *Tenants* table in the PR that adds its worker.
- The UI is at `https://prefect.tail1afe5a.ts.net`, on the tailnet only.

### 3.6 What tvbf has built

Merged on tvbf `main`: `orchestration/` (its `pyproject.toml`, `uv.lock`, `flows/command.py`,
`late.py`, `wait.py`, `deployments.py`, `register.py`, `guard.py`, `jobs.py`, and tests),
`scripts/tvbf-worker.sh`, `docker-compose.worker.yml`, `src/tvbf/jobs/deploy_gate.py`, the
revision check in `src/tvbf/jobs/scheduled.py`, and the Dockerfile, Taskfile, pre-commit,
CI and Dependabot changes that carry them. `flows/batch_wait.py` is tvbf's own and is not
ported.

**The gate is proven on this Coolify** (NEU-2548's comment, 2026-11-28): with the gate
exiting 1, Coolify marked the deployment `failed` and the old container kept running,
healthy. Two facts from that run govern §4.2:

- Coolify runs the pre-deployment command **in the running container**. The image that
  carries the gate must be deployed before the command is set.
- Coolify posts a failed deployment to `#alerts` (ops `smtp-relay.md`). It never retries one.

### 3.7 Prefect facts this design leans on

- A process worker runs each flow run as a child process. `--with-healthcheck` serves
  `GET /health` on port 8080.
- Re-registering a deployment is an upsert. Nothing prunes one that is no longer declared.
- A scheduled run that is not picked up turns Late and never expires.
- A worker stopped with SIGTERM kills its flow processes and leaves their runs `Running`.
- A flow's delayed retry sleeps in-process.

## 4. Design

### 4.1 What runs where

| Resource | Image | Process | Pre-deployment command | Auto Deploy |
| --- | --- | --- | --- | --- |
| `upcoming-movies-backend` (the API) | `prod` target | uvicorn | the gate from M1 until the last Coolify task is deleted, then none | on |
| `backlotter-worker` | the same `prod` target | a Prefect process worker on pool `backlotter-jobs` | the gate, from its first deploy | on |
| `prefect-server` (shared, ops') | ops `prefect/Dockerfile` | `prefect server start` | none | off |

The app never imports Prefect and never calls its API. A flow never imports `upmovies` and
never reads the app's tables. They meet at a command's argument list and its exit code.

**This differs from tvbf in one way.** tvbf built its gate last, so its worker deployed by
hand for a while. Here the gate exists before the worker does, so the worker is gated and on
Auto Deploy from its first day.

### 4.2 The deploy gate

`python -m upmovies.deploy_gate`, in `src/upmovies/deploy_gate.py`. Ported from tvbf's
`jobs/deploy_gate.py`, without its advisory-lock half.

- It exits **1**, logging one line for each run it found (`deploy refused: a <kind> run is
  in flight (<id>)`), while any `ingest_run` row is live.
- **Live** means `status = 'running'` and `COALESCE(last_progress_at, started_at)` newer
  than `INGEST_STALE_RUN_MINUTES`. That is the complement of `mark_stale_runs_cancelled`'s
  rule. Both read one predicate: `ingest/runs.py` gains `find_live_runs(session, *,
  stale_after_minutes)` and the cleanup is rewritten onto the shared predicate.
- It exits **0** otherwise, logging `no run in flight; the deploy may proceed`.
- An error escapes as a traceback and a non-zero exit, so the gate **fails closed**. A
  database that does not answer refuses the deploy.
- It pings no deadman and reports nothing to Bugsink. A refused deploy is the gate working.
- It runs none of `pipeline_run`'s configuration guards and opens no run row.

Two gaps are accepted (ADR-0031):

- The instant between two stages of the daily job has no live row.
- A run that died without finalizing refuses deploys until its heartbeat is 30 minutes old.

The gate is a check, not a lock. A job that starts in the seconds between the check and the
container swap is not protected. Jobs start on the hour, so a deploy that begins at :59 is
the case.

**In Coolify, by hand.** The pre-deployment command is `python -m upmovies.deploy_gate`,
with the container set to the compose service's name (`upmovies-backend` on the API,
`backlotter-worker` on the worker).

1. Merge the PR and let it deploy. The running container must carry the gate before the
   command is set.
2. Run it on the box: `docker exec <container> python -m upmovies.deploy_gate; echo $?`.
   With no run in flight it prints the pass line and `0`.
3. Set the pre-deployment command.
4. **Prove a refusal** by redeploying during a real run. The hourly job starts at :00, and
   the sweep runs from 05:00 UTC. Coolify's deployment row reads `failed`, its log holds
   `deploy refused`, and `docker ps` still shows the old container. Paste all three into the
   ticket. No fake run row is written to prove it.
5. **Prove a pass** by redeploying with no run in flight.

**While the gate is on the API** (M1 until the cutover ends), a backend merge during any run
does not deploy. That covers the hourly job's few minutes each hour, providers from 04:00,
and the sweep from 05:00 to about 08:00 UTC. The `#alerts` post is the prompt to redeploy by
hand. The next merge outside a run carries the change too.

### 4.3 The schema check

Ported from tvbf's `jobs/scheduled.py`, strict as tvbf has it (ADR-0031 decision 7).

- In `pipeline_run._run_mode`, after the usage checks and before any configuration guard or
  run row, every mode except `raise-test-error` compares the revision in
  `app.alembic_version` with the head the image's `migrations/` carries
  (`alembic.script.ScriptDirectory`).
- If they differ in either direction, the job logs both revisions, pings its own deadman
  down with `the image and the schema disagree: redeploy the worker`, and exits 1. It opens
  no run row.
- If `app.alembic_version` does not exist (`to_regclass` is null), the check passes. The
  test database is built with `create_all` and has no such table.
- `pipeline_run` gains one mapping from a mode (and cadence) to its deadman setting, used
  by this check. The `run_*` functions keep reading their own setting.
- The gate does not run the check.

While jobs still run in the API container the check always passes, because the API migrates
at start. It starts to matter when the worker exists.

**What it costs, accepted.** A migration merged while the worker's deploy is refused stops
every later job until the worker is redeployed. The hourly job's down ping, within the hour,
is the alarm. A job started in the seconds between a worker deploy finishing and the API's
migration finishing also refuses.

**The migration rule.** `AGENTS.md` gains: a migration must leave the previous image's jobs
working. Add first; remove in a later release, once the worker has moved. The check stops a
job from *starting* on a stale image. Only the rule protects a run that is already mid-flight
when the API migrates.

### 4.4 Credits snapshots

**The table.** `ingest.sweep_credits_snapshot`, modelled in `ingest/models.py` (already
registered in `upmovies/models.py`), with a migration:

| Column | Type | Notes |
| --- | --- | --- |
| `person_id` | integer, primary key | As `load_seed_person_ids` returns it. **No foreign key**: a seed can be a person the catalog holds no row for (NEU-1124). |
| `fetched_at` | timestamptz, not null | When TMDB answered. |
| `followed` | boolean, not null | Whether the attachments were built with `followed=True`. |
| `attachments` | JSONB, not null | A list of `{"tmdb_id", "title", "role"}`. Empty for a person with no undated credit at an enumerated role, which is most people. |

**The setting.** `SWEEP_ENUMERATE_REUSE_HOURS`, default `12`, in `config.py`, `.env.example`
and `docker-compose.prod.yml` (seeded at the code default and pinned by
`tests/unit/test_config.py`, as the other sweep settings are).
`validate_sweep_configuration` refuses a value below 0 or at or above 24: at 24 hours
tomorrow's sweep would reuse today's snapshots and stop walking the seed set. `0` turns
reuse off; snapshots are still written.

**The loop.** `_collect_attachments` changes as follows.

- Before the loop it loads every snapshot for the seed set in one query.
- A person whose snapshot is **fresh** (`fetched_at` newer than the window) and whose stored
  `followed` equals today's is **reused**: the attachments come from the snapshot and no
  request is made. The heartbeat still ticks. The abort guard is neither advanced nor reset.
- Anyone else is fetched as today. On success the snapshot is upserted and committed, one
  commit for each person, which is the pipeline's commit-per-item contract. An empty answer
  is saved as an empty list.
- A 404 tombstones the person as today and deletes any snapshot of theirs.
- A failed request writes no snapshot.
- After a loop that was **not** aborted, snapshots older than the window are deleted. A
  stale snapshot is useless by definition, and this is what stops rows of people who have
  left the seed set from accumulating.

**Reporting.** `EnumerateResult` gains `people_reused`. `sweep_detail`'s enumerate clause
and the opening log line report it when it is above zero (`… seeds (N reused)`), so
`/admin/runs` shows a resumed run for what it is.

**What a rerun looks like.** Nothing reruns a dead sweep. The owner starts one (§4.13), or
the next 05:00 run does.

- A rerun inside the window reuses every person the dead run reached and fetches the rest.
- Tomorrow's 05:00 run finds every snapshot older than the window, reuses none and walks
  the whole seed set. The discovery cadence ADR-0013 chose is unchanged.
- The judge loop refetches every candidate it has not admitted. Films the dead run admitted
  count as `already_known` in the rerun, so the two runs' counters differ.

**Tests** (integration, with respx): a run saves one snapshot for each person fetched, empty
ones included; a second run inside the window makes no credits request and reaches the same
tallies; a stale snapshot is refetched; a flipped `followed` is refetched; a 404 deletes the
snapshot; `SWEEP_ENUMERATE_REUSE_HOURS=0` fetches everyone; an abort partway leaves the
snapshots written before it and prunes nothing; a completed loop prunes stale rows.
`tests/integration/test_migrations.py` covers the table. The snapshot fixtures follow the
suite's rule on shared expensive state.

### 4.5 Watch paths

Both resources get the same *Watch paths*, one pattern to a line:

```
!frontend/**
!docs/**
!tests/**
!.github/**
!**/*.md
```

- Coolify's rule (ops `monorepo-backlotter.md`, `Application::matchPaths`, v4.6.0): the last
  match wins, and a list of only negations matches everything they do not. A merge deploys
  when any changed file is outside all five.
- **`**/*.md` matches a Markdown file at the repository root** (settled by NEU-2650): `**`
  compiles to `.*` and swallows the `/` after it, giving `^.*[^/]*\.md$`, so the `!*.md`
  line first drafted here is dropped. The matcher is unchanged from v4.6.0 through v4.7.10.
- The proof is two merges: one that touches only `docs/` or a `.md` file and creates no
  deployment row, and one that touches `src/` and deploys.
- `SOURCE_COMMIT`, and with it `service.version` and the Bugsink release, then names the
  last commit that deployed, not `main`'s tip.
- The ticket updates ops `monorepo-backlotter.md`'s record in an ops PR.

### 4.6 The orchestration project and its tooling

Ported from tvbf's NEU-2551.

```
orchestration/
  pyproject.toml     # name backlotter-orchestration; requires-python >=3.13; prefect pinned to the exact tag in ops prefect/Dockerfile
  uv.lock
  flows/
    deployments.py   # the table (§4.9). Standard library only.
    command.py       # run a command, map its exit (§4.7)
    late.py          # the missed-run rule (§4.8)
    wait.py          # the wait (§4.10)
    jobs.py          # one flow per job
    guard.py         # the version guard (§4.12)
    register.py      # python -m flows.register --pool backlotter-jobs (§4.11)
  tests/
scripts/backlotter-worker.sh
docker-compose.worker.yml
```

- **The image.** The `base` stage installs `tini` and runs a second sync:
  `UV_PROJECT_ENVIRONMENT=/opt/prefect-venv uv sync --locked --no-cache --no-dev --project orchestration`.
  The `dev` stage syncs it again with its dev group, so pytest stays out of `prod`. The app
  stays in the system Python, so `python` is the app's and Prefect is always called by its
  full path, `/opt/prefect-venv/bin/prefect`. The `dev` and `prod` stages copy
  `orchestration/`. The ticket records the size the second environment adds.
- **Tasks.** `task test:flows` runs `/opt/prefect-venv/bin/python -m pytest orchestration/tests`
  in the backend container. `task deps:lock:flows` locks `orchestration/`. `task test` does
  not collect `orchestration/tests`.
- **Lint and types.** Ruff's `include` gains `orchestration/**/*.py`. `task typecheck` runs
  a second pyright pass over `orchestration/` on `/opt/prefect-venv`.
- **Pre-commit.** The Python hooks' `files` pattern gains
  `^orchestration/(pyproject\.toml|uv\.lock)$`, and a `test-flows` hook runs `task test:flows`
  after the `test` hook. Hooks run in order, so one test process at a time still holds.
- **CI.** `ci.yml` gains an `orchestration` job written in this repository (`uv sync` of the
  project, ruff, pyright, pytest), added to the `changes` filter and to the `ci` gate's
  `needs`. The shared `python.yml@v1` workflow is not changed.
- **Dependabot.** A second `uv` entry for `/orchestration`, on `updates/dependencies`, that
  ignores `prefect`. A Prefect upgrade follows ops' *Upgrade* procedure.
- **Flow tests** use Prefect's in-process test server (`prefect_test_harness`).

### 4.7 The command contract

Ported from tvbf's NEU-2552, with backlotter's command and exit codes.

A flow runs the command Coolify runs today, wrapper included:

```
/usr/local/bin/opentelemetry-instrument /usr/local/bin/python -m upmovies.pipeline_run <mode> [<cadence>]
```

| Exit | Flow run state | Deadman |
| --- | --- | --- |
| 0 | `Completed` | the job pinged up |
| 1 | `Failed` | the job pinged down (a failed stage, a crash, or the schema check) |
| 2 | `Failed` | none: a usage error means the table is wrong, and a test prevents it |
| killed by the flow's timeout | `Failed(name="Timed out")` | **the flow pings down** |
| died by a signal (negative return code) | `Failed(name="Killed")` | **the flow pings down** |

`run_command(argv, *, job, timeout_seconds, deadman_env) -> State` in `flows/command.py`:

- Starts `argv` with `subprocess.Popen`, working directory `/app`, the worker's environment,
  in a new session. It refuses any `argv` that does not begin with the wrapper, the
  interpreter, `-m` and `upmovies.pipeline_run`.
- **`argv` is a list built in code. Nothing is ever joined into a shell string.**
- The command's stdout and stderr are inherited, so they reach the container's log and
  SigNoz, not Prefect. The flow logs the argument list, the exit code and the duration.
  **A job's output is never stored in Prefect**: the digest jobs log per reader.
- At `timeout_seconds` it sends SIGTERM to the command's process group, waits 30 seconds,
  then SIGKILL. It then pings the deadman down with
  `<job>: killed by the flow's timeout after N s`.
- A negative return code pings down with `<job>: died by signal N`.
- When the flow's own process is told to stop, it pings down with
  `<job>: stopped with the flow's process`, then stops the command's process group.
- The ping is §3.2's protocol, re-implemented in a few lines with `httpx`.

No flow has `retries`. No deployment takes parameters: the one argument a job has, the
digest's cadence, is fixed in its row.

**Unlike tvbf, there is no silent exit 0.** No backlotter job declines to start beside
another run of itself, so `Completed` always means the job ran and pinged up.

A test in the app's suite loads `orchestration/flows/deployments.py` by file path and
asserts, for every row: its mode is one `pipeline_run` accepts (`pipeline_run` exports the
set of modes, and `_run_mode`'s error message reads from it); a `digest` row carries a
cadence in `SEND_CADENCES`; and its `deadman_env` is a `Settings` alias.

### 4.8 The missed-run rule

Ported unchanged from tvbf's `flows/late.py`. Called first by every flow.

- It applies only to a run the scheduler created. A run started by hand is never missed.
- If the run starts more than the row's `tolerance_minutes` (30) after its scheduled time,
  the flow logs it and returns `Cancelled(name="Missed")`. It runs no command and pings
  nothing. The job's deadman goes silent and fires, as it does today when a Coolify task
  is missed.

A missed digest loses nothing: the backlog is the `queued` rows, and the next day's run
mails them.

### 4.9 The deployments table

`flows/deployments.py` holds one row per job and imports nothing outside the standard
library. Pool `backlotter-jobs`, deployment name `scheduled`, cron in UTC.

| Flow | Arguments (after `-m upmovies.pipeline_run`) | Cron | Timeout | Deadman variable | Runs after |
| --- | --- | --- | --- | --- | --- |
| `backlotter-hourly` | `hourly` | `0 * * * *` | 1800 s | `HEALTHCHECK_HOURLY_URL` | — |
| `backlotter-providers` | `providers` | `0 4 * * *` | 1800 s | `HEALTHCHECK_PROVIDERS_URL` | — |
| `backlotter-sweep` | `sweep` | `0 5 * * *` | 14400 s | `HEALTHCHECK_SWEEP_URL` | — |
| `backlotter-purge` | `purge` | `0 7 * * *` | 300 s | `HEALTHCHECK_PURGE_URL` | — |
| `backlotter-daily` | `daily` | `0 9 * * *` | 7200 s | `HEALTHCHECK_DAILY_URL` | `backlotter-sweep` |
| `backlotter-notify` | `notify` | `0 10 * * *` | 1800 s | `HEALTHCHECK_NOTIFY_URL` | `backlotter-daily` |
| `backlotter-digest-daily` | `digest daily` | `30 10 * * *` | 1800 s | `HEALTHCHECK_DIGEST_DAILY_URL` | `backlotter-notify` |
| `backlotter-digest-weekly` | `digest weekly` | `30 10 * * 4` | 1800 s | `HEALTHCHECK_DIGEST_WEEKLY_URL` | `backlotter-notify` |

- Each row also has `active` (false until its cutover ticket) and `tolerance_minutes` (30).
- A row carries `args`, a tuple, where tvbf's carries a module: backlotter has one module
  and eight argument lists.
- **Timeouts are Coolify's values, read from `coolify-db` by NEU-2654** on 2026-12-01, with
  the query in ops `scheduled-task-telemetry.md` (*Read the current commands*) widened to
  select `timeout`. The same read corrected §3.1. A timeout covers the command, not the
  wait before it. Changing one is not in scope.
- Providers follows nothing. Its release-date pass writes rows the sweep cards hours later,
  in the sweep's own last phases.
- The hourly job follows nothing. It and the daily job's `feeds` stage overlap at 09:00
  today, and still do.
- **This table is the one place in the repository a schedule is written.** `AGENTS.md`,
  `CLAUDE.md` and the README name a job and point here.
- Tests assert: every row has a timeout; every *Runs after* name is a flow in the
  table; the *Runs after* graph has no cycle; every flow name starts with `backlotter-`;
  and **the weekly digest's cron weekday is the code default of `SLATE_WEEKDAY`**. That last
  test is in the app's suite, beside §4.7's. It closes the AGENTS.md gotcha that nothing can
  see whether the weekly schedule and the slate day agree.

### 4.10 The wait

Ported from tvbf's `flows/wait.py` (NEU-2554). Called by a flow after the missed-run rule
and before its command.

- A row with no *Runs after* does not wait.
- Otherwise the flow asks Prefect's API for flow runs of the named flows that are
  `Pending` or `Running`, or `Scheduled` with an expected start in the last 30 minutes (a
  late run not yet picked up). While any exists, it sleeps 30 seconds and asks again.
- **The wait is capped at 45 minutes.** At the cap the flow logs a warning and runs its
  command anyway. A job that runs out of order is a day late on some data. A job that does
  not run at all is worse.
- If the API read fails, the flow logs it and runs its command.
- The flow logs how long it waited and for which flow.
- **The wait sees only runs Prefect started.** A job started with `task`, `docker exec` or
  an admin trigger is invisible to it.
- An upstream that fails, is missed or crashes never silences a downstream: the downstream
  waits until the upstream's run has ended, in any state, and then runs.

**What the order is for.**

- *daily after sweep*: films the sweep admits are in the retrieval index before the link
  stage runs (ADR-0013). If the sweep overruns 09:00, the daily job now starts when it ends,
  up to 09:45. With the sweep's 14400 s timeout (§3.1), a sweep that starts on time is
  stopped at 09:00, so it overruns only by its kill grace or a late start: the order
  matters most when the timeout is raised, which is NEU-2660's to weigh.
- *notify after daily*: notify reads the events the daily job published.
- *the digests after notify*: a digest mails the rows notify queued.

**Kuma intervals.** A waiting job pings up to 45 minutes later than the day before, and a
25-hour monitor leaves 60 minutes of slack. The cutover ticket for each waiting job widens
its monitor from 25 h to **26 h** in its ops PR: `backlotter/daily`, `backlotter/notify`
and `backlotter/digest-daily`. `backlotter/digest-weekly` stays at 8 d.

The ticket that builds the wait records, in the ticket, 30 days of run durations by kind
from `ingest.ingest_run` (`finished_at - started_at`, the average and the maximum). The
figures are evidence for the cap, not a gate on it: 45 minutes and 26 hours are decided.

### 4.11 Registering

Ported from tvbf's `flows/register.py`.
`/opt/prefect-venv/bin/python -m flows.register --pool backlotter-jobs`:

- Makes sure the work pool exists (type `process`).
- Upserts every row, with code located by
  `flow.from_source(source="/app/orchestration", entrypoint="flows/jobs.py:<function>")`.
- Sets each schedule's `active` explicitly, so the table wins over a toggle made in the UI.
  With `BACKLOTTER_SCHEDULES_ACTIVE=false` in the environment every schedule is registered
  inactive, whatever the table says. That is the quick way back during the cutover.
- Sets `PREFECT_FLOWS_HEARTBEAT_FREQUENCY=180` for every deployment's runs, so a run beats
  three times inside the server automation's 540 s.
- Deletes any deployment on `backlotter-jobs` that the table no longer names.
- Never touches another pool's deployments. If a deployment of a row's name is on another
  pool, it raises `RegisterError` naming it and its pool, and writes nothing.
- Makes and changes no automation.
- Running it twice changes nothing the second time.

### 4.12 The worker

`scripts/backlotter-worker.sh backlotter-jobs`, ported from `scripts/tvbf-worker.sh`:

1. Wait up to 60 seconds for `GET $PREFECT_API_URL/health`, using the image's Python.
2. **Version guard** (`flows.guard`): exit non-zero if the server is older than the
   installed Prefect. A container that exits never becomes healthy.
3. `python -m flows.register --pool backlotter-jobs`.
4. `exec /opt/prefect-venv/bin/prefect worker start --pool backlotter-jobs --type process
   --with-healthcheck`. No `--limit`: jobs overlap today, and still may.

`docker-compose.worker.yml`: one service, `backlotter-worker`, built from the `prod` target.

- Command: `tini -g -- /app/scripts/backlotter-worker.sh backlotter-jobs`.
- No ports, no Traefik labels. It runs no migrations.
- Health check: `GET http://localhost:8080/health`, with the image's Python, and a start
  period that covers the script's wait, the guard and the register.
- Environment: **every variable `docker-compose.prod.yml` passes, with the same
  expression**, plus `PREFECT_API_URL` and `PREFECT_API_AUTH_STRING`. The one difference is
  `service.name=backlotter-worker` in `OTEL_RESOURCE_ATTRIBUTES`.
- **A parity test** in the app's suite compares the two files: the worker's variable names
  are the API's plus the two Prefect ones, and every shared variable's expression is
  identical except `OTEL_RESOURCE_ATTRIBUTES`. A variable added to one file and not the
  other fails the suite.
- **Amended 2026-12-01 (NEU-2657):** the worker's file leaves out the API's
  `SERVICE_FQDN_UPMOVIESBACKEND_8000`, and the parity test exempts `SERVICE_FQDN_*`. It is
  Coolify's directive routing the API's domain to its service and port, not an app setting;
  in the worker's file it would either dangle or ask Coolify for a domain this resource must
  not have. The hash rule below already lets Coolify's per-resource variables differ.

In Coolify, by hand, in the project that holds `upcoming-movies-backend`:

- A Docker Compose application from `neuroticsasquat-ch/backlotter`, compose file
  `/docker-compose.worker.yml`, named `backlotter-worker`.
- No domain. *Connect to Predefined Network* on. *Include SOURCE_COMMIT in build* on.
- Watch paths as §4.5. Pre-deployment command as §4.2. **Auto Deploy on.**
- **Its environment is the API's, copied in Coolify's developer view, plus the two Prefect
  variables.** The compose seeds alone are wrong for production (§3.4): a worker left on
  them would run a sweep with `SWEEP_ENABLED` unset, which admits nothing and reports green.
- **The ticket proves the two environments agree by value, without printing one.** Run this
  in each container and diff the two outputs:

  ```
  python -c "import os,hashlib; [print(k, hashlib.sha256(v.encode()).hexdigest()[:12]) for k, v in sorted(os.environ.items())]"
  ```

  The only lines that may differ are `HOSTNAME`, `OTEL_RESOURCE_ATTRIBUTES`, the two
  `PREFECT_*` variables and Coolify's own per-resource variables. Paste the names that
  differ into the ticket, never a value or a hash of a secret.
- **A value changed later in one resource's Coolify UI must be changed in the other's.**
  `AGENTS.md` says so, beside the shadowing gotcha, with the command above.

Things this changes elsewhere:

- **SigNoz** shows job spans under `backlotter-worker`, not `upcoming-movies-backend`.
- **Bugsink** is unchanged: the same DSN, and the same `pipeline_mode` tag.
- **Ops `prefect-server.md`** gains backlotter's row in *Tenants*, and backlotter in
  *Upgrade* step 1's check, in the ops PR that goes with the worker.

### 4.13 Running a job by hand

- **A whole job, as scheduled:** *Run* on its deployment in the Prefect UI.
- **Anything else:** `docker exec` into the `backlotter-worker` container.
- **One stage:** the admin triggers (`POST /admin/ingest/tmdb`, `feeds`, `link`,
  `synthesize`) are unchanged. A run started this way lives in the API process. After the
  cutover the API has no gate, so a merge can end it. The docs say so.
- The `task` targets in localdev are unchanged.
- After a job's cutover, never start it in the API container.

### 4.14 Retries, timeouts and a replaced worker

Ported from ADR-0052 decision 6 by way of tvbf: **Prefect records and does not react.**

- No flow retries, no Prefect notifications, no Prefect concurrency limits. Only the
  pipelines retry, per item, as today. The deadmans stay the only alerts.
- **Nothing guards against two runs of one job.** That is as it was. Prefect's *Run* button
  makes it one click easier. Credits snapshots are safe under it: each upsert is one row.
- A flow's timeout is its row's (§4.9).

**A worker container replaced mid-run.** The gate makes this rare. A host reboot, an
out-of-memory kill and a deploy forced past the gate still do it.

| Who | What it does | When |
| --- | --- | --- |
| The flow | Pings the job's deadman down and stops the command (§4.7). | At once, if it was told to stop. Not at all on a SIGKILL. |
| Prefect's server | Marks the flow run `Crashed`. | After 540 s without a heartbeat. |
| Stale-run cleanup | Marks the `ingest_run` row `cancelled`. | At the next job start, or API start, after the row's heartbeat is 30 minutes old. |
| The gate | Keeps refusing deploys. | Until the row's heartbeat is 30 minutes old. |
| Kuma | Fires on silence. | At the monitor's interval, when no ping was sent at all. |

- The two heartbeats are separate and do not read each other. Prefect's is the flow
  process's, every 180 s, and tells the server the flow is alive. `ingest_run`'s is the
  pipeline's, and tells the app the run is alive.
- Nothing reruns the job. The owner reruns it from the Prefect UI, and a sweep rerun reuses
  its snapshots (§4.4).
- `pipeline_run` does not handle SIGTERM. The row waits for cleanup, as today.

### 4.15 Localdev

Not in scope.

- Flows are tested against Prefect's in-process test server.
- The first end-to-end run is the purge, started by hand on the box in M2 while every
  schedule is inactive. It makes no model call and sends no mail.
- If a later ticket needs a dev server, ss.fm's ADR-0052 amendment names the place: a shared
  one in `tbc-localdev-infra`, built from ops' `prefect/` directory.

### 4.16 The cutover

Four stages, one ticket each. Upstream moves before downstream, because a flow can only wait
for a run Prefect started.

| Stage | Jobs | Do it | First scheduled run |
| --- | --- | --- | --- |
| 1 | purge | away from 07:00 UTC | the next 07:00 |
| 2 | hourly, providers | just after an hourly run ends | the next :00, and the next 04:00 |
| 3 | sweep, daily | after the daily job ends, before 04:00 UTC | the next 05:00 and 09:00 |
| 4 | notify, digest daily, digest weekly | after 11:00 UTC | the next 10:00 and 10:30, and the next Thursday 10:30 |

Stage 3 moves its two jobs in one PR, so the daily job's first Prefect run has an upstream
to wait on. Between stages, a job still on Coolify is held by the clock, as today.

Each ticket is a PR, then manual steps.

**The PR**

- Sets `active=True` for the stage's rows.
- Rewrites those jobs' notes in `AGENTS.md` (*Coolify scheduled tasks*), `CLAUDE.md` and
  `README.md`, and the comments in `pipeline_run.py` and `docker-compose.prod.yml` that say
  Coolify schedules them. The notes say where the job runs, what it waits for, and point at
  the table for its schedule.

**The steps**

1. Check that no run of the stage's jobs is in flight (`/admin/runs`, or the gate by hand).
2. **Disable** the stage's scheduled tasks in Coolify. Do not delete them. Confirm
   `enabled = f` in `coolify-db`.
3. Merge. The worker deploys itself, behind its gate, and registers the rows active.
4. Confirm in the Prefect UI that each job's next run is scheduled at its cron.
5. **The bar: one green run.** After the first scheduled run of each job, record in the
   ticket: the Prefect run, created by the scheduler and `Completed`; a `succeeded`
   `ingest_run` row of each kind the job opens; and the Kuma monitor's up heartbeat at that
   run's end.
6. **Delete** the Coolify tasks. Confirm in `coolify-db` that their rows are gone.
7. An ops PR changes the jobs' rows in `scheduled-task-telemetry.md` and
   `uptime-kuma-monitors.md` to name the Prefect deployment and the worker, widens the
   intervals §4.10 names, and appends a log entry.

- **Roll back** by setting `BACKLOTTER_SCHEDULES_ACTIVE=false` on the worker and
  redeploying it, or by reverting the PR, then re-enabling the Coolify tasks.
- One run proves the plumbing: the worker's environment, its network, the command and the
  ping. The job's code has not changed, and its deadman covers every later run.
- **Stage 1 adds purge to ops' tables**, which do not list it yet (§3.1).
- **Stage 3's sweep run is also the proof of §4.4 in production**: its detail line reads
  as before, with no `reused` clause on a first walk.
- **Stage 4 also ends the interim.** Once its Coolify tasks are deleted, the API's
  pre-deployment command is cleared (§4.1), confirmed in `coolify-db`. No text in the
  repository, outside dated history and this spec, then says a backlotter job runs as a
  Coolify scheduled task, and `coolify-db` holds no scheduled task for any backlotter
  resource. Stage 4 stays open until the next Thursday's weekly digest is green.

### 4.17 The docs

Beyond each stage's own notes:

- **`AGENTS.md`**: the migration rule (§4.3); the gate and what a refusal means; the worker's
  environment being a second copy (§4.12); *Production deployments* naming two resources.
- **`CLAUDE.md`**: the Architecture section's entrypoints, the commands table
  (`task test:flows`, `task deps:lock:flows`), and the ADR count.
- **`docs/deploy/v0.3.0-release-runbook.md`**: a dated note at §2 step 4 and a line in §5
  saying the sweep's schedule and timeout now live in `orchestration/flows/deployments.py`,
  and correcting `0 7` to `0 5`. The runbook is a record and is not rewritten.
- **`docs/adr/0003`**: a dated amendment pointing at ADR-0031.
- **Ops**: `prefect-server.md` (*Tenants*, *Upgrade*), `scheduled-task-telemetry.md`,
  `uptime-kuma-monitors.md`, `monorepo-backlotter.md` (watch paths).

## 5. Decisions (from the interview, 2026-11-30)

| # | Decision | Where |
| --- | --- | --- |
| D1 | Port tvbf's build. A flow runs today's command and maps its exit. Prefect records and does not react. | §4.6 to §4.12 |
| D2 | The gate goes on the API first, and moves to the worker with the jobs. | §4.1, §4.2 |
| D3 | A refused deploy is redeployed by hand. Coolify's `#alerts` post is the prompt. | §4.2 |
| D4 | The gate reads live `ingest_run` rows only. No advisory locks, no duplicate-run guard. | §4.2, §4.14 |
| D5 | Enumerate saves a credits snapshot for each person and reuses the fresh ones (12 h). | §4.4 |
| D6 | Order moves into code: daily after sweep, notify after daily, the digests after notify. | §4.10 |
| D7 | The admin triggers are left alone and documented. The goal is a *scheduled* run. | §4.13 |
| D8 | A killed run is reported as ported. `pipeline_run` gains no signal handling. | §4.14 |
| D9 | No Prefect in localdev. | §4.15 |
| D10 | Four cutover stages: purge; hourly and providers; sweep and daily; notify and the digests. | §4.16 |
| D11 | Watch paths are narrowed on both resources. | §4.5 |
| D12 | A migration must leave the previous image's jobs working. A mid-run break is accepted and loud. | §4.3 |
| D13 | The schema check is strict, as tvbf's. A warn-and-run check was offered and declined. | §4.3 |
| D14 | *Job* is the word for one `pipeline_run` mode on its schedule. | `CONTEXT.md` |

Names: resource and compose service `backlotter-worker`; pool `backlotter-jobs`; flows
`backlotter-<job>`; deployment `scheduled`; `python -m upmovies.deploy_gate`;
`scripts/backlotter-worker.sh`; `BACKLOTTER_SCHEDULES_ACTIVE`; `SWEEP_ENUMERATE_REUSE_HOURS`;
`ingest.sweep_credits_snapshot`.

## 6. Milestones and tickets

Created in Linear on 2026-11-30. Every work ticket carries `repo:backlotter`. None is
labelled `planit`.

### M1 — A deploy cannot end a run, and a dead sweep resumes

No Prefect yet. This milestone alone closes the 2026-11-30 incident.

| Ticket | What | Spec | Blocked by |
| --- | --- | --- | --- |
| NEU-2645 | Story: A backend deploy never ends a run | | |
| NEU-2649 | Add the deploy-gate command and gate the API's deploys | §4.2 | — |
| NEU-2650 | Stop docs-only merges from deploying the backend | §4.5 | — |
| NEU-2646 | Story: An interrupted sweep picks up where it stopped | | |
| NEU-2651 | Save a credits snapshot per seed person and reuse the fresh ones | §4.4 | — |

Shared contracts: *live* has one definition, read by the gate and by stale-run cleanup; the
gate's command, exit codes and log lines (§4.2); the snapshot table, its setting and the
`(N reused)` clause (§4.4); the watch-path lines, identical on every resource (§4.5).

### M2 — Prefect stands up and starts nothing

| Ticket | What | Spec | Blocked by |
| --- | --- | --- | --- |
| NEU-2647 | Story: Prefect knows backlotter's eight jobs and starts none of them | | |
| NEU-2652 | Add the orchestration project: Prefect's environment in the image, and its tooling | §4.6 | — |
| NEU-2653 | Run a job's command from a flow and map its exit to the run's state | §4.7, §4.8 | NEU-2652 |
| NEU-2654 | Register deployments from a table in code | §4.9, §4.11 | NEU-2653 |
| NEU-2655 | Make a flow wait for the flows it runs after | §4.10 | NEU-2654 |
| NEU-2656 | Refuse a job on an image that disagrees with the schema | §4.3 | NEU-2649 |
| NEU-2657 | Stand up the worker resource, gated and on Auto Deploy, and start one purge run by hand | §4.12 | NEU-2649, NEU-2650, NEU-2654, NEU-2656 |

Shared contracts: the names in §5; the command and its exit map (§4.7); a table row's
fields (§4.9); nothing of a job's output in Prefect, and no parameters; the compose parity
test and the hash proof (§4.12); the schema check's message (§4.3); Prefect pinned to ops'
tag.

NEU-2656 follows NEU-2649 only because one of its tests runs the gate.

### M3 — The cutover

| Ticket | What | Spec | Blocked by |
| --- | --- | --- | --- |
| NEU-2648 | Story: Prefect schedules backlotter's jobs, and Coolify schedules nothing | | |
| NEU-2658 | Cut over the purge to Prefect | §4.16 stage 1 | NEU-2657 |
| NEU-2659 | Cut over the hourly job and providers to Prefect | §4.16 stage 2 | NEU-2658 |
| NEU-2660 | Cut over the sweep and the daily job to Prefect | §4.16 stage 3 | NEU-2659, NEU-2655 |
| NEU-2661 | Cut over notify and the digests to Prefect, clear the API's gate, and sweep the docs | §4.16 stage 4, §4.17 | NEU-2660 |

Shared contracts: every stage follows §4.16; a task is disabled before the merge and
deleted after one green run; one green run is a scheduler-created `Completed` Prefect run, a
`succeeded` row of each kind, and a Kuma up heartbeat; a waiting job's monitor goes to 26 h;
rollback is `BACKLOTTER_SCHEDULES_ACTIVE=false`, then re-enabling the Coolify tasks.

## 7. Open items (not blocking)

- ~~**Coolify's timeouts for seven jobs, and purge's wrapper, are unread** (§3.1).~~ Read by
  NEU-2654 on 2026-12-01. The sweep's is 14400 s, not 36000: whether four hours is enough
  for a sweep with the cast tranche open is the sweep's cutover ticket's (NEU-2660) to
  weigh, against the durations NEU-2655 records.
- **The sweep's full duration** is not measured here: enumerate's first loop is about
  2.4 hours by the incident's rate. The wait's ticket records 30 days of durations (§4.10).
- **The Coolify project's name** that holds `upcoming-movies-backend` is not recorded in the
  repository. The worker's ticket records it.
