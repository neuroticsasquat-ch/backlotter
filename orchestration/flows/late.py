"""The missed-run rule (project spec §4.8).

Ported from tvbf's `orchestration/flows/late.py` (its NEU-2552); every backlotter row has
a tolerance, so none is exempt.

Prefect never expires a late run, and a worker that comes back after an outage runs the
whole backlog: a daily chain scheduled for 09:00 could start in the evening, after the
jobs that read what it publishes. So a run the scheduler created that starts later than
its tolerance does nothing and is recorded as missed. The job's deadman then goes silent
and fires, as it does today when a Coolify task is missed. A run started by hand is never
missed. Every flow calls this first.
"""

from datetime import UTC, datetime, timedelta

from prefect.client.schemas.objects import FlowRun, State
from prefect.states import Cancelled


def missed_run_state(
    flow_run: FlowRun | None,
    *,
    tolerance_minutes: int,
    now: datetime | None = None,
) -> State | None:
    """`Cancelled(name="Missed")` if this run is a missed run, else None."""
    if flow_run is None or not flow_run.auto_scheduled:
        return None
    scheduled = flow_run.expected_start_time
    if scheduled is None:
        return None
    lateness = (now or datetime.now(UTC)) - scheduled
    if lateness <= timedelta(minutes=tolerance_minutes):
        return None
    minutes = int(lateness.total_seconds() // 60)
    return Cancelled(
        name="Missed",
        message=(
            f"started {minutes} minutes after its scheduled time "
            f"{scheduled.isoformat()}; the tolerance is {tolerance_minutes}"
        ),
    )
