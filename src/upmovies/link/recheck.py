"""The recheck: the daily link run reopens a rejection whose candidates have gained a film
(NEU-3057, ADR-0036, NEU-3040 D-3040.2).

A link rejection used to be final. Under the hourly cadence a story is judged within the hour
it is fetched, often before its film is in the catalog: in NEU-3040's four training weeks 96 of
405 should-publish stories were fetched first. So once a day, before the daily run selects its
pending stories, a story goes back to `pending` when all of these hold:

1. it is a **recheckable rejection**: the link call's own rejection (`link_decided_by =
   'model'` and one of the link call's notes), or a rejection for having no candidates;
2. it is inside the link stage's recency window;
3. retrieval, run now against the run's own index, finds it a film that entered the catalog
   after its verdict (`catalog.film.created_at` later than `news.story.linked_at`).

Never a classifier rejection, which does not read the film, a rule rejection by
`link/rule.py`, a cluster-stage rejection (its `link_note` is the cluster stage's own), a
manual unlink, or a link. Condition 3 reads retrieval's candidates rather than the ranker's
top k that `identity>cluster-news` offers: asking the inference service about every rejection
to decide which to reopen would score each one twice. A reopened story whose new film the
ranker leaves out is rejected again, at one link call's cost, and is not reopened a second
time for the same film, since its new verdict postdates the film.

A reopened story keeps what it was in `news.story.link_reopened` and loses its verdict, so the
link stage judges it as it judges any pending story, and counts it the same way.
"""

import logging
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.catalog.models import Film
from upmovies.link.linker import LINK_CALL_REJECTION_NOTES, NOT_NEWS_NOTE, story_dek
from upmovies.link.retrieval.index import CandidateIndex
from upmovies.link.retrieval.select import select_candidates
from upmovies.link.rule import RULE_NO_CANDIDATES
from upmovies.news.models import Story

log = logging.getLogger(__name__)


def recheckable_rejection() -> ColumnElement[bool]:
    """The SQL predicate for a recheckable rejection: the link call's, or no-candidates."""
    return (Story.link_status == "rejected") & or_(
        Story.link_note == RULE_NO_CANDIDATES,
        (Story.link_decided_by == "model")
        & or_(
            Story.link_note.in_(LINK_CALL_REJECTION_NOTES),
            Story.link_note.like(f"{NOT_NEWS_NOTE}:%"),
        ),
    )


def new_films(
    film_ids: Sequence[UUID], created: Mapping[UUID, datetime], verdict_at: datetime
) -> list[UUID]:
    """The films among `film_ids` that entered the catalog after `verdict_at`."""
    return [f for f in film_ids if (at := created.get(f)) is not None and at > verdict_at]


def reopen(story: Story, films: Sequence[UUID], now: datetime) -> None:
    """Put `story` back to `pending`, keeping its verdict in `link_reopened`.

    Every verdict column is cleared, as on a story the link stage has not decided, so nothing
    reads a stale verdict while the story waits and the new one is written whole. Only the last
    reopening is kept: a story is reopened again only by a film newer than its new verdict."""
    assert story.linked_at is not None
    story.link_reopened = {
        "reopened_at": now.isoformat(),
        "films": [str(f) for f in films],
        "verdict": {
            "decided_by": story.link_decided_by,
            "decided_at": story.linked_at.isoformat(),
            "note": story.link_note,
            "rule": story.link_rule,
        },
    }
    story.link_status = "pending"
    story.film_id = None
    story.link_confidence = None
    story.link_note = None
    story.linked_at = None
    story.link_decided_by = None
    story.link_rule = None
    story.link_basis = None


async def reopen_rechecked(
    session_factory: Callable[[], AsyncSession],
    *,
    index: CandidateIndex,
    cutoff: datetime,
    threshold: float,
    limit: int,
) -> int:
    """Reopen every rejection the recheck takes (module docstring), and return how many.

    Retrieval reads each story as the link stage will, on the same index, threshold and cap. Only
    films created inside the recency window are read: a film older than that predates every
    verdict the window holds."""
    now = datetime.now(UTC)
    async with session_factory() as s:
        created = {
            film_id: at
            for film_id, at in (
                await s.execute(select(Film.id, Film.created_at).where(Film.created_at >= cutoff))
            ).all()
        }
        if not created:
            return 0
        stories = (
            (
                await s.execute(
                    select(Story).where(
                        recheckable_rejection(),
                        Story.linked_at.is_not(None),
                        Story.linked_at < max(created.values()),
                        func.coalesce(Story.published_at, Story.fetched_at) >= cutoff,
                    )
                )
            )
            .scalars()
            .all()
        )
        reopened = 0
        for story in stories:
            assert story.linked_at is not None
            candidates = select_candidates(
                index, headline=story.title, dek=story_dek(story), threshold=threshold, limit=limit
            )
            films = new_films(
                [c.film.film_id for c in candidates.candidates], created, story.linked_at
            )
            if films:
                reopen(story, films, now)
                reopened += 1
        await s.commit()
    if reopened:
        log.info("recheck reopened %d rejected stories whose candidates gained a film", reopened)
    return reopened
