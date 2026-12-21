"""Classifier health: the share of a link run's scored stories the news-value classifier
rejects (NEU-3047, D-3047.12).

A classifier rejection is silent and final, and link is the repo's one lossy stage: a story the
classifier wrongly rejects is never seen by a model and ages out of the recency window. So every
link run under `identity>cluster-news` writes an `ingest.run_classifier_health` row and judges
the share on two tiers, as retrieval health does:

- **Soft**: a share under `WARN_LOW` or over `WARN_HIGH` flags the row and names itself in the
  run's detail. It does not fail the run.
- **Hard**: a share at or over `REJECT_MAX` finalizes the run `failed`. The stories are already
  decided; `AGENTS.md` gives the query that resets the run's classifier rejections to `pending`.

Neither tier reads fewer than `MIN_STORIES` scored stories. A run that scored fewer, as an hourly
run does, is judged together with the link runs before it, until the window holds the minimum
(NEU-3057, `ingest/health_window.py`). The hold-out's share was 0.518 over the window and 0.43
to 0.76 by day.
"""

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.ingest.health_window import earlier_rows
from upmovies.ingest.models import RunClassifierHealth

log = logging.getLogger(__name__)

WARN_LOW = 0.30
WARN_HIGH = 0.80
REJECT_MAX = 0.95
MIN_STORIES = 50


@dataclass
class ClassifierTally:
    """What the run's service calls decided, folded in as each batch commits."""

    stories_scored: int = 0
    classifier_rejections: int = 0
    candidates_retrieved: int = 0
    candidates_offered: int = 0

    @property
    def share(self) -> float | None:
        if not self.stories_scored:
            return None
        return self.classifier_rejections / self.stories_scored


@dataclass(frozen=True)
class WindowedTally:
    """The tally both tiers judge, and how many link runs it spans."""

    tally: ClassifierTally
    runs: int


async def trailing_tally(
    session_factory: Callable[[], AsyncSession],
    *,
    run_id: UUID,
    tally: ClassifierTally,
    min_stories: int = MIN_STORIES,
) -> WindowedTally:
    """This run's tally, widened over the earlier runs' rows until it holds `min_stories`
    scored stories (NEU-3057). A failed read is logged and leaves this run judged alone."""
    try:
        rows = await earlier_rows(
            session_factory,
            RunClassifierHealth,
            stories=lambda row: row.stories_scored,
            run_id=run_id,
            have=tally.stories_scored,
            need=min_stories,
        )
    except Exception:
        log.exception("reading the classifier health window failed")
        return WindowedTally(tally, 1)
    widened = ClassifierTally(
        stories_scored=tally.stories_scored,
        classifier_rejections=tally.classifier_rejections,
        candidates_retrieved=tally.candidates_retrieved,
        candidates_offered=tally.candidates_offered,
    )
    for taken in rows:
        row = taken.row
        widened.stories_scored += taken.of(row.stories_scored)
        widened.classifier_rejections += taken.of(row.classifier_rejections)
        widened.candidates_retrieved += taken.of(row.candidates_retrieved)
        widened.candidates_offered += taken.of(row.candidates_offered)
    return WindowedTally(widened, 1 + len(rows))


def soft_breach_note(
    tally: ClassifierTally, *, low: float, high: float, min_stories: int
) -> str | None:
    """The detail clause for a share outside `[low, high]`, or None."""
    share = tally.share
    if share is None or tally.stories_scored < min_stories:
        return None
    if share < low or share > high:
        return (
            f"classifier rejection share {share:.3f} outside [{low:.2f}, {high:.2f}] "
            f"({tally.classifier_rejections} of {tally.stories_scored} scored)"
        )
    return None


def hard_breach_error(tally: ClassifierTally, *, maximum: float, min_stories: int) -> str | None:
    """The run's error for a share at or over `maximum`, or None."""
    share = tally.share
    if share is None or tally.stories_scored < min_stories:
        return None
    if share >= maximum:
        return (
            f"classifier rejected {tally.classifier_rejections} of {tally.stories_scored} scored "
            f"stories ({share:.3f} >= {maximum:.2f}): reset the run's classifier rejections to "
            "pending once the service is fixed (AGENTS.md)"
        )
    return None


def model_checksums(health: Mapping[str, Any] | None) -> dict[str, str | None]:
    """The three models' SHA-256 from the service's `/health`, None where it did not say."""
    models = (health or {}).get("models") or {}
    return {key: (models.get(key) or {}).get("sha256") for key in ("news", "ranker", "tagger")}


async def record_classifier_health(
    session_factory: Callable[[], AsyncSession],
    *,
    run_id: UUID,
    tally: ClassifierTally,
    soft_breach: bool,
    checksums: Mapping[str, str | None],
) -> None:
    """Write the run's classifier health row. Logs and returns on failure; never raises: a
    telemetry row is not worth failing a run whose stories are decided, and the tiers are read
    off the tally, not the row."""
    try:
        async with session_factory() as s:
            s.add(
                RunClassifierHealth(
                    run_id=run_id,
                    stories_scored=tally.stories_scored,
                    classifier_rejections=tally.classifier_rejections,
                    candidates_retrieved=tally.candidates_retrieved,
                    candidates_offered=tally.candidates_offered,
                    soft_breach=soft_breach,
                    news_model_sha256=checksums.get("news"),
                    ranker_model_sha256=checksums.get("ranker"),
                    tagger_model_sha256=checksums.get("tagger"),
                )
            )
            await s.commit()
        log.info(
            "classifier health: scored=%d rejected=%d retrieved=%d offered=%d",
            tally.stories_scored,
            tally.classifier_rejections,
            tally.candidates_retrieved,
            tally.candidates_offered,
        )
    except Exception:
        log.exception("recording classifier health failed")
