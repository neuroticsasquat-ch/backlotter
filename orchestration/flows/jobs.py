"""One flow per scheduled job (project spec §4.7 to §4.9).

Ported from tvbf's `orchestration/flows/jobs.py`. Each flow applies the missed-run rule,
waits while a flow it runs after is in flight (§4.10), builds its argument list from its
row of the deployments table, and returns the state its command's exit maps to. No flow
has retries and none takes a parameter (spec §4.7, §4.14).
"""

from collections.abc import Callable
from datetime import datetime

from prefect import flow
from prefect.client.schemas.objects import FlowRun, State
from prefect.context import FlowRunContext

from flows import command
from flows.command import run_command, run_logger
from flows.deployments import BY_FLOW, Deployment
from flows.late import missed_run_state
from flows.wait import wait_for_upstream


def _current_flow_run() -> FlowRun | None:
    context = FlowRunContext.get()
    return context.flow_run if context is not None else None


def argv_for(row: Deployment) -> list[str]:
    """The command a run of `row` starts: `pipeline_run` with the row's arguments."""
    return command.argv_for(*row.args)


def run_job(
    row: Deployment,
    *,
    flow_run: FlowRun | None = None,
    now: datetime | None = None,
    runner: Callable[..., State] | None = None,
) -> State:
    """The body every job's flow shares.

    `flow_run` defaults to the current run and `runner` to `run_command`. The wait and
    the command are looked up when called, so a test can replace either. A missed run
    does not wait, runs no command and pings nothing; the row's timeout covers the
    command, not the wait.
    """
    if flow_run is None:
        flow_run = _current_flow_run()
    missed = missed_run_state(flow_run, tolerance_minutes=row.tolerance_minutes, now=now)
    if missed is not None:
        run_logger().warning("%s: missed run, %s", row.name, missed.message)
        return missed
    wait_for_upstream(row)
    return (runner or run_command)(
        argv_for(row),
        job=row.job,
        timeout_seconds=row.timeout_seconds,
        deadman_env=row.deadman_env,
    )


@flow(name="backlotter-hourly", retries=0)
def backlotter_hourly() -> State:
    """The hourly feeds pass, the same one the daily chain runs."""
    return run_job(BY_FLOW["backlotter-hourly"])


@flow(name="backlotter-providers", retries=0)
def backlotter_providers() -> State:
    """The watch-provider, video and release-date poll (D-27)."""
    return run_job(BY_FLOW["backlotter-providers"])


@flow(name="backlotter-sweep", retries=0)
def backlotter_sweep() -> State:
    """The discovery sweep (ADR-0013)."""
    return run_job(BY_FLOW["backlotter-sweep"])


@flow(name="backlotter-purge", retries=0)
def backlotter_purge() -> State:
    """The purge of accounts past their deletion date, accounts never verified (NEU-3474) and
    expired sessions (ADR-0030), then the reconcile of subscriptions with Stripe (NEU-3413) and
    the renewal notices (NEU-3420)."""
    return run_job(BY_FLOW["backlotter-purge"])


@flow(name="backlotter-daily", retries=0)
def backlotter_daily() -> State:
    """The daily chain: tmdb, feeds, link, synthesize."""
    return run_job(BY_FLOW["backlotter-daily"])


@flow(name="backlotter-notify", retries=0)
def backlotter_notify() -> State:
    """The notification decision pass (D-31), which queues digest rows."""
    return run_job(BY_FLOW["backlotter-notify"])


@flow(name="backlotter-digest-daily", retries=0)
def backlotter_digest_daily() -> State:
    """The daily digest (D-33)."""
    return run_job(BY_FLOW["backlotter-digest-daily"])


@flow(name="backlotter-digest-weekly", retries=0)
def backlotter_digest_weekly() -> State:
    """The weekly digest, with the reader's slate (D-33, DC-2)."""
    return run_job(BY_FLOW["backlotter-digest-weekly"])


@flow(name="backlotter-images", retries=0)
def backlotter_images() -> State:
    """The images job: every image the catalog names, stored in the image host's bucket."""
    return run_job(BY_FLOW["backlotter-images"])
