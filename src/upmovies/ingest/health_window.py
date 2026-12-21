"""The trailing window a link run's health checks read (NEU-3057, ADR-0037).

Retrieval health and classifier health each refuse to judge fewer than 50 stories, and an
hourly link run brings about 10. Judged run by run, neither check would ever fire again. So a
run whose own count is under the minimum is judged together with the link runs before it:
the newest earlier health rows, until the window holds exactly the minimum, inside `LOOKBACK`.
A run that reaches the minimum alone, as the daily run does, is judged alone, as before.

The window is counted in stories, not hours, so that it is as short as the minimum allows: a
collapse that starts this hour is a large share of a 50-story window at once, where a day's
window would dilute it among 24 healthy hours. For the same reason the oldest row the window
reaches is taken only in the share it needs: the daily run's 200 stories would otherwise fill
the window for hours after it and dilute any fault in them.

A link run that fails stops its chain before `synthesize`, so nothing is published while runs
keep failing. Two rules keep a fault from failing the hourly job after it is fixed:

- **A failed run's row is left out.** Its fault has been reported, and the window starts again
  from the runs after it. A fault that persists fills the new window within a run or two and
  fails it again.
- **A run that judged no story is not judged.** It has nothing to say about the stage now.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.ingest.models import IngestRun, RunClassifierHealth, RunRetrievalHealth

# How far back an earlier run may still count. A window that has to reach further than a day
# for its stories is judging a stretch of near-silence, which is not a reading of the stage now.
LOOKBACK = timedelta(hours=24)

# The most earlier rows read. At about 10 stories an hour, 50 is five; the cap only matters for
# a run of hourly runs that found nothing, which count no stories.
MAX_ROWS = 48


@dataclass(frozen=True)
class Share[Row: (RunRetrievalHealth, RunClassifierHealth)]:
    """An earlier health row the window takes, and the share of its counts it takes: 1.0 for
    every row but the oldest, which may be taken in part."""

    row: Row
    share: float

    def of(self, count: int) -> int:
        """`count`, one of the row's counters, cut to the share taken."""
        return round(count * self.share)


async def earlier_rows[Row: (RunRetrievalHealth, RunClassifierHealth)](
    session_factory: Callable[[], AsyncSession],
    model: type[Row],
    *,
    stories: Callable[[Row], int],
    run_id: UUID,
    have: int,
    need: int,
) -> Sequence[Share[Row]]:
    """The earlier health rows of `model` the window takes, newest first, each with its share:
    as many as bring `have` stories (this run's own) up to `need`, each row's counted by
    `stories`. None when this run reaches `need` alone, or judged no story. A row is a candidate
    when it is inside `LOOKBACK`, is not this run's, and its run did not finalize `failed`.

    Raises on a failed read: the caller decides what a window it could not read means."""
    if have >= need or have == 0:
        return []
    async with session_factory() as s:
        rows = (
            (
                await s.execute(
                    select(model)
                    .join(IngestRun, IngestRun.id == model.run_id)
                    .where(
                        model.created_at >= datetime.now(UTC) - LOOKBACK,
                        model.run_id != run_id,
                        IngestRun.status != "failed",
                    )
                    .order_by(model.created_at.desc())
                    .limit(MAX_ROWS)
                )
            )
            .scalars()
            .all()
        )
    taken: list[Share[Row]] = []
    for row in rows:
        if have >= need:
            break
        count = stories(row)
        if count == 0:
            continue
        taken.append(Share(row, min(1.0, (need - have) / count)))
        have += min(count, need - have)
    return taken
