"""`python -m upmovies.deploy_gate` — refuse a deploy while a run is in flight (NEU-2649).

The **pre-deployment command** of the Coolify resources that run jobs (spec
`bl-prefect-adoption-project-spec.md` §4.2, ADR-0031 decision 1). A deploy replaces the
container every job runs in, so a deploy mid-run ends that run without a traceback, a
finalized row or a down ping. Coolify stops a deploy whose pre-deployment command fails, so
this exits **1**, logging one `deploy refused` line per run, while any `ingest.ingest_run`
row is live by `find_live_runs`' rule — the same predicate the stale-run cleanup cancels the
complement of. It exits **0** otherwise.

An error, a database that does not answer included, escapes as a traceback and a non-zero
exit, so the gate fails closed: a deploy it could not vouch for waits for one it can.

Ported from tvbf's `jobs/deploy_gate.py` without its advisory-lock half: every backlotter
job already writes a heartbeated run row. Two gaps are accepted for that (ADR-0031): the
instant between two stages of the daily job has no live row, and a run that died without
finalizing refuses deploys until its heartbeat is `INGEST_STALE_RUN_MINUTES` old.

It is a check, not a lock: a job that starts between the check and the container swap is
not protected.

Nothing here pings a deadman, reports to Bugsink, runs `pipeline_run`'s configuration guards
or opens a run row. The gate is not a job, and a refused deploy is the gate working; Coolify
shows its output and posts the failed deployment to `#alerts`.
"""

import asyncio
import logging
import sys

from upmovies.config import Settings, get_settings
from upmovies.db import SessionLocal
from upmovies.ingest.runs import find_live_runs
from upmovies.logging_config import configure_logging

log = logging.getLogger(__name__)


async def check(settings: Settings) -> int:
    """The gate, minus logging setup. Returns the process exit code."""
    async with SessionLocal() as session:
        live = await find_live_runs(session, stale_after_minutes=settings.ingest_stale_run_minutes)
    for found in live:
        log.error("deploy refused: a %s run is in flight (%s)", found.kind, found.id)
    if live:
        return 1
    log.info("no run in flight; the deploy may proceed")
    return 0


def main() -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    return asyncio.run(check(settings))


if __name__ == "__main__":
    sys.exit(main())
