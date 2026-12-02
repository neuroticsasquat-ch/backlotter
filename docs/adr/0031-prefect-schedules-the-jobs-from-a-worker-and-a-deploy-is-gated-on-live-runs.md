# ADR-0031 — Prefect schedules the jobs from a worker of their own, and a deploy is gated on live runs

**Status:** Accepted 2026-11-30 (bl: Prefect Adoption,
`../specs/bl-prefect-adoption-project-spec.md`). Built by that project's tickets: Prefect
starts every job since the cutover's last stage (NEU-2661, 2026-12-01), and the API's gate is
cleared once that stage's Coolify tasks are deleted. Supersedes [ADR-0003](0003-ingestion-scheduling-coolify-in-process.md)'s
choice of scheduler and its accepted consequence that a deploy may end a run. ADR-0003's
other decisions stand: a job is one command, its stages run in sequence in one process, and
a deadman is the alert.

## Context

The eight jobs run as Coolify scheduled tasks that `docker exec` into the API container.
ADR-0003 accepted that "a deploy mid-run restarts the container". That was cheap while the
longest run was a few minutes.

It is not cheap now. On 2026-11-30 the 05:00 UTC sweep died six minutes into enumerate,
1,250 of 29,712 seed people done. PR #481 had merged at 05:05:32 UTC and Coolify replaced
the container the sweep was running in. The run left no traceback, no finalized row and no
down ping, and it admitted nothing. Enumerate keeps every filmography in memory until all of
them are fetched, which now takes about 2.4 hours, so a kill at any point loses the whole
walk.

Two more things live only in the Coolify UI, where the repository cannot see or check them:
each job's schedule, and the order between jobs (sweep before daily, daily before notify,
notify before the digests), which is held by gaps on a clock.

A shared Prefect server already runs on the box (ops `docs/runbooks/prefect-server.md`),
with sundayspin.fm and tvbf as tenants. tvbf's build is merged and is the nearest match to
this repository.

## Decision

1. **A deploy gate guards every container that runs jobs.** `python -m upmovies.deploy_gate`
   exits 1 while any `ingest_run` row is live, and is the resource's Coolify pre-deployment
   command. It goes on the API resource first, because that is where jobs run today. It moves
   to the worker when the jobs do, and comes off the API.
2. **The jobs move to a worker of their own**, `backlotter-worker`: a second Coolify resource
   built from the API's image, running a Prefect process worker on work pool `backlotter-jobs`
   against the shared server. The API then only serves HTTP.
3. **Prefect schedules the eight jobs, from a table in code.** Each is a deployment whose flow
   runs the job's existing command and maps its exit code to the run's state. The table is
   the one place in the repository a schedule is written. Flow and pool names carry a
   `backlotter-` prefix, because names are shared across the server.
4. **Prefect has its own Python environment.** The app never imports Prefect, and a flow
   never imports `upmovies` or reads its tables.
5. **Prefect records and does not react.** No flow retries, no Prefect notifications, no
   Prefect concurrency limits. The Kuma deadmans stay the only alerts and `ingest_run` stays
   the record the app reads.
6. **Order is held by jobs that wait.** Each job keeps its own cron and its own deadman. A
   flow waits, up to a cap, while a run of a flow it follows is pending, running or late,
   and then runs.
7. **A job refuses to start on an image that disagrees with the schema.** The API migrates at
   start and the worker's deploy can be refused, so a job compares `app.alembic_version`
   with its image's head before it does any work.
8. **A refused deploy is redeployed by hand.** Coolify already posts a failed deployment to
   `#alerts`. Nothing retries it.
9. **Enumerate saves a credits snapshot per seed person and reuses the fresh ones**, so a
   run that does end early costs the minutes since its last request.

## Considered options

- **The gate alone, and keep Coolify's scheduled tasks.** Rejected. The gate would have to
  stay on the API for good, so every backend merge between 05:00 and about 08:00 UTC would be
  refused. Schedules and order would stay in a UI.
- **The worker first and its gate after the cutover**, tvbf's order. Rejected: the sweep
  would stay exposed to every merge until the last job moved.
- **Advisory locks as the gate's signal**, as ss.fm has. Rejected for now: this repository
  has none, and every job already writes a heartbeated row. The cost is two gaps, both
  accepted: the instant between two stages of the daily job has no live row, and a run that
  died without finalizing refuses deploys until its heartbeat goes stale.
- **A gate that retries or waits.** Rejected: a flow that calls Coolify's deploy API puts a
  Coolify token in the worker, and a wait cannot cover a three-hour sweep.
- **A permanent gate on the API as well**, so a migration can never land under a run.
  Rejected for the same nightly refusals. A written rule covers it instead (Consequences).
- **Resuming a dead run explicitly**, with a checkpoint that belongs to the run. Rejected: it
  needs rules for which run to adopt. Snapshots that belong to the person need none.
- **Walking the seed set incrementally across days.** Not taken here. It would change how
  soon an undated film is discovered, which is ADR-0013's decision to reopen, not this one's.
- **Splitting the daily job into Prefect tasks.** Not taken: it changes the fail-fast chain
  and its one deadman ping for a rerun nobody has needed.

## Consequences

- **A merge during a run does not deploy.** Until the cutover that is the API: a backend
  merge between 05:00 and about 08:00 UTC waits for a redeploy by hand. After it, only the
  worker is refused, and it runs the previous image until it is redeployed.
- **A migration merged during a run stops every later job until the worker is redeployed.**
  The API migrates, the worker's deploy is refused, and decision 7 then refuses each job at
  its start with a down ping. This is deliberate: nothing runs on an image that disagrees
  with the schema. A check that only warned was considered and rejected.
- **A migration must leave the previous image's jobs working.** The API deploys ungated after
  the cutover and migrates at start, so a migration can land under a run that is mid-flight
  on the older image. Add first, and remove in a later release once the worker has moved. A
  migration that breaks this fails that run loudly: its row is `failed`, its deadman goes
  down, and it is rerun by hand.
- **The worker's environment is a second copy of the API's.** A variable added to one
  resource and not the other breaks a job at its next run. A test compares the two compose
  files' variable names.
- **A run started from an admin trigger is outside all of this.** It lives in the API
  process, and an API deploy can end it. A whole job is started from the Prefect UI.
- **Nothing guards against two runs of one job.** That is as it was. Prefect adds a *Run*
  button, so it is one click easier to do.
- **A wait sees only runs Prefect started.** A job started with `task`, `docker exec` or an
  admin trigger is invisible to it.
- **A crashed run is rerun by hand.** A run whose worker was replaced stays `Running` in
  Prefect until the server's heartbeat automation marks it `Crashed` after 540 s. Its
  `ingest_run` row stays `running` until stale-run cleanup cancels it.
- **Job telemetry moves** to `service.name=backlotter-worker` in SigNoz.
- **A Prefect upgrade is ops' procedure:** the server first, then `orchestration/uv.lock`.
