"""The deployments table: one row per scheduled job (project spec §4.9).

Standard library only. The app's suite loads this file by its path and checks every row
against `pipeline_run` and `Settings` (`tests/unit/test_orchestration_deployments.py`),
and the app's environment has no Prefect.

**This table is the one place in the repository a job's schedule is written.** Ported
from tvbf's `orchestration/flows/deployments.py` (its NEU-2553), except that a row
carries `args` where tvbf's carries a module: backlotter has one module,
`upmovies.pipeline_run`, and nine argument lists. No deployment takes a parameter
(spec §4.7): the one argument a job has, the digest's cadence, is fixed in its row.

The crons, commands and timeouts are Coolify's scheduled tasks as read from
`coolify-db` on 2026-12-01 (NEU-2654's comment): the port moves where a number lives,
not what it is, and tightening a timeout is not in scope. The one later change is the
sweep's cron, moved to 07:30 by NEU-2704, whose deploy moves Coolify's task with it. A
timeout covers the command, not the wait before it. `runs_after` is recorded here and
acted on by the wait (spec §4.10, NEU-2655).

Each row was inactive until its cutover ticket set it (spec §4.16): until then Prefect
knew the job and started none of it, and Coolify still did. `active` defaults to False,
so a row added later registers paused until it is set. Stage 1 set the purge (NEU-2658),
stage 2 the hourly job and providers (NEU-2659), stage 3 the sweep and the daily job
(NEU-2660), stage 4 notify and the two digests (NEU-2661). Every row is now active, and
Coolify schedules no backlotter job. The images job (NEU-3106) was born on Prefect, active.
"""

from collections.abc import Mapping
from dataclasses import dataclass

# The one work pool every backlotter deployment is on.
POOL = "backlotter-jobs"

# The prefix of every flow name. The shared server's flow names are unique across
# every tenant on it, so the prefix is backlotter's namespace (spec §3.5).
FLOW_PREFIX = "backlotter-"

# A scheduled run that starts later than this is a missed run (spec §4.8).
DEFAULT_TOLERANCE_MINUTES = 30


@dataclass(frozen=True)
class Deployment:
    """One deployment of one job's flow."""

    flow: str
    # The job's arguments, after `python -m upmovies.pipeline_run`: its mode, and the
    # digest's cadence.
    args: tuple[str, ...]
    # UTC.
    cron: str
    timeout_seconds: int
    # The environment variable that holds the job's deadman URL: a `Settings` alias.
    deadman_env: str
    # The flows this one waits for (spec §4.10), by flow name.
    runs_after: tuple[str, ...] = ()
    active: bool = False
    tolerance_minutes: int = DEFAULT_TOLERANCE_MINUTES
    pool: str = POOL
    deployment: str = "scheduled"

    @property
    def name(self) -> str:
        return f"{self.flow}/{self.deployment}"

    @property
    def entrypoint(self) -> str:
        """Where Prefect finds the flow: `flows/jobs.py:<function>`, its name with `_`."""
        return f"flows/jobs.py:{self.flow.replace('-', '_')}"

    @property
    def job(self) -> str:
        """The job's name in a deadman message the flow sends: its flow, unprefixed."""
        return self.flow.removeprefix(FLOW_PREFIX)

    @property
    def mode(self) -> str:
        """The `pipeline_run` mode the row runs."""
        return self.args[0]


DEPLOYMENTS: tuple[Deployment, ...] = (
    # Follows nothing. Feeds, then link and synthesize since NEU-3057 (ADR-0037). It and
    # the daily job overlap from 09:00; their link runs take turns on a lock, not on a
    # wait, so the hour's run skips them while the daily job holds it. Prefect starts it
    # since cutover stage 2 (NEU-2659).
    Deployment(
        flow="backlotter-hourly",
        args=("hourly",),
        cron="0 * * * *",
        timeout_seconds=1800,
        deadman_env="HEALTHCHECK_HOURLY_URL",
        active=True,
    ),
    # Follows nothing: its release-date pass writes rows the sweep cards hours later, in
    # the sweep's own last phases. Prefect starts it since cutover stage 2 (NEU-2659).
    Deployment(
        flow="backlotter-providers",
        args=("providers",),
        cron="0 4 * * *",
        timeout_seconds=1800,
        deadman_env="HEALTHCHECK_PROVIDERS_URL",
        active=True,
    ),
    # 07:30, after TMDB publishes the day's movie export at about 07:17 UTC, so the export
    # diff reads today's file rather than yesterday's (NEU-2704, ADR-0013 as amended
    # 2026-12-01). It was 05:00 until then. The diff downloads after the person walk, about
    # 20 minutes in, which is more margin again. Four hours, not the 36000 the runbook set in
    # August and the spec assumed: Coolify held 14400. Prefect starts it since cutover stage 3
    # (NEU-2660), in the same PR as the daily job, so the daily job's wait sees its run.
    Deployment(
        flow="backlotter-sweep",
        args=("sweep",),
        cron="30 7 * * *",
        timeout_seconds=14400,
        deadman_env="HEALTHCHECK_SWEEP_URL",
        active=True,
    ),
    # Follows nothing, and nothing follows it. The first job Prefect starts (NEU-2658,
    # cutover stage 1): it makes no model call. A missed day fails the next run if an
    # annual renewal notice was due on it (NEU-3420); the rest of the job catches up without
    # harm. The timeout is for its reconcile (NEU-3413), which makes a Stripe call for each
    # subscriber. In an outage it gives up after ten, each of which can take 30 seconds to fail.
    Deployment(
        flow="backlotter-purge",
        args=("purge",),
        cron="0 7 * * *",
        timeout_seconds=900,
        deadman_env="HEALTHCHECK_PURGE_URL",
        active=True,
    ),
    # After the sweep, so the films it admits are in the retrieval index before the link
    # stage runs (ADR-0013). Prefect starts it since cutover stage 3 (NEU-2660).
    Deployment(
        flow="backlotter-daily",
        args=("daily",),
        cron="0 9 * * *",
        timeout_seconds=7200,
        deadman_env="HEALTHCHECK_DAILY_URL",
        runs_after=("backlotter-sweep",),
        active=True,
    ),
    # Notify reads the events the daily job published. Prefect starts it since cutover
    # stage 4 (NEU-2661), with both digests, so each digest's wait sees its run.
    Deployment(
        flow="backlotter-notify",
        args=("notify",),
        cron="0 10 * * *",
        timeout_seconds=1800,
        deadman_env="HEALTHCHECK_NOTIFY_URL",
        runs_after=("backlotter-daily",),
        active=True,
    ),
    # A digest mails the rows notify queued.
    Deployment(
        flow="backlotter-digest-daily",
        args=("digest", "daily"),
        cron="30 10 * * *",
        timeout_seconds=1800,
        deadman_env="HEALTHCHECK_DIGEST_DAILY_URL",
        runs_after=("backlotter-notify",),
        active=True,
    ),
    # Thursdays, the code default of `SLATE_WEEKDAY`: the app's suite holds the two
    # together, so the weekly digest and the daily's slate day cannot drift apart.
    Deployment(
        flow="backlotter-digest-weekly",
        args=("digest", "weekly"),
        cron="30 10 * * 4",
        timeout_seconds=1800,
        deadman_env="HEALTHCHECK_DIGEST_WEEKLY_URL",
        runs_after=("backlotter-notify",),
        active=True,
    ),
    # Stores every image the catalog names in the image host's bucket (NEU-3106, ADR-0036). At
    # 12:00, after the daily chain (09:00, two hours at most) and the notify and digest slots
    # behind it, so the films and people they ran on are in the catalog when this reads it. It
    # waits for no other job and none waits for it. The run's own budget is an hour, as a
    # live run holds the worker's deploys; the timeout is the same two hours as the daily's.
    Deployment(
        flow="backlotter-images",
        args=("images",),
        cron="0 12 * * *",
        timeout_seconds=7200,
        deadman_env="HEALTHCHECK_IMAGES_URL",
        active=True,
    ),
)

BY_FLOW: Mapping[str, Deployment] = {row.flow: row for row in DEPLOYMENTS}
