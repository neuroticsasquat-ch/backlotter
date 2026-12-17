"""The one-off correction of cast updates that reported a billing move (NEU-3078, D-3078.8).

It runs against production once, so what matters is the blast radius: a departure by somebody
still in the cast goes, and the casting it superseded is published again; a departure by
somebody who did leave stays; a rise by somebody there all along goes; a card with a story is
left alone; and a second run finds nothing.
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select

from scripts.prune_billing_move_cards import prune
from tests.fixtures.catalog import add_film
from upmovies.app.models import Notification
from upmovies.catalog.models import Film, FilmCredit, FilmCreditChange, Person
from upmovies.news.models import Event, EventStory, EventSummary, Story

FIRST_SIGHT = datetime(2026, 9, 1, tzinfo=UTC)
BEFORE = FIRST_SIGHT - timedelta(days=200)


def _credit_id(created: datetime, person_id: int) -> str:
    return f"{int(created.timestamp()):08x}{person_id:016x}"


async def _film(session, tmdb_id: int = 1) -> Film:
    return await add_film(session, tmdb_id, credits_observed_at=FIRST_SIGHT)


async def _person(session, person_id: int, name: str) -> None:
    session.add(Person(id=person_id, name=name))
    await session.flush()


async def _in_cast(session, film, person_id: int, *, created: datetime = BEFORE) -> None:
    session.add(
        FilmCredit(
            credit_id=_credit_id(created, person_id),
            film_id=film.id,
            person_id=person_id,
            credit_type="cast",
            department="Acting",
            credit_order=7,
        )
    )
    await session.flush()


async def _row(session, film, person_id: int, change: str, at: datetime) -> None:
    session.add(
        FilmCreditChange(
            film_id=film.id,
            person_id=person_id,
            credit_type="cast",
            job=None,
            change=change,
            changed_at=at,
        )
    )
    await session.flush()


async def _card(session, film, event_type: str, names: list[str], at: datetime, **fields) -> Event:
    event = Event(
        film_id=film.id,
        event_type=event_type,
        confidence="rumored",
        provenance="catalog",
        occurred_at=at,
        subject_key=names,
        **fields,
    )
    session.add(event)
    await session.flush()
    session.add(
        EventSummary(
            event_id=event.id,
            summary="template",
            model="deterministic",
            prompt_version="v1",
            source_updated_at=at,
        )
    )
    await session.flush()
    return event


async def _get(session, event_id: UUID) -> Event | None:
    return (
        await session.execute(
            select(Event).where(Event.id == event_id),
            execution_options={"populate_existing": True},
        )
    ).scalar_one_or_none()


async def _summary(session, event_id: UUID) -> str:
    stmt = select(EventSummary.summary).where(EventSummary.event_id == event_id)
    return (await session.execute(stmt)).scalar_one()


async def _count(session, model, *where) -> int:
    stmt = select(func.count()).select_from(model).where(*where)
    return (await session.execute(stmt)).scalar_one()


async def _departures(session, make_user):
    """One departure by two people still in the cast, which superseded their casting card, and
    one naming somebody still in it and somebody who left, which superseded two cards."""
    user = await make_user(email="tom@example.com")
    film = await _film(session)
    for person_id, name in ((1, "Jason Schwartzman"), (2, "Jake Johnson"), (3, "Gone Person")):
        await _person(session, person_id, name)
    await _in_cast(session, film, 1)
    await _in_cast(session, film, 2)

    casting = await _card(
        session, film, "casting", ["jason schwartzman"], FIRST_SIGHT + timedelta(days=1)
    )
    slip_at = FIRST_SIGHT + timedelta(days=10)
    await _row(session, film, 1, "removed", slip_at)
    slip = await _card(session, film, "cast_removed", ["jason schwartzman"], slip_at)
    casting.status, casting.superseded_by = "superseded", slip.id
    session.add(
        Notification(
            user_id=user.id, event_id=slip.id, kind="digest", channel="email", status="sent"
        )
    )

    johnson = await _card(
        session, film, "casting", ["jake johnson"], FIRST_SIGHT + timedelta(days=2)
    )
    gone = await _card(session, film, "casting", ["gone person"], FIRST_SIGHT + timedelta(days=3))
    mixed_at = FIRST_SIGHT + timedelta(days=20)
    await _row(session, film, 2, "removed", mixed_at)
    await _row(session, film, 3, "removed", mixed_at)
    mixed = await _card(session, film, "cast_removed", ["jake johnson", "gone person"], mixed_at)
    for card in (johnson, gone):
        card.status, card.superseded_by = "superseded", mixed.id
    await session.commit()
    return casting, slip, johnson, gone, mixed


async def test_a_dry_run_reports_and_changes_nothing(session, make_user):
    casting, slip, _, _, mixed = await _departures(session, make_user)

    corrections = await prune(session, apply=False)

    by_id = {c.event_id: c for c in corrections}
    assert by_id[slip.id].deletes and by_id[slip.id].restored == [casting.id]
    # By user id, not address: the dry run's output goes on the ticket.
    assert [status for _, status, _ in by_id[slip.id].notifications] == ["sent"]
    assert (by_id[mixed.id].kept, by_id[mixed.id].dropped) == (["gone person"], ["jake johnson"])
    assert await _get(session, slip.id) is not None


async def test_a_false_departure_is_deleted_and_its_casting_published_again(session, make_user):
    casting, slip, _, _, _ = await _departures(session, make_user)

    await prune(session, apply=True)

    assert await _get(session, slip.id) is None
    assert await _count(session, Notification, Notification.event_id == slip.id) == 0
    restored = await _get(session, casting.id)
    assert restored is not None
    assert (restored.status, restored.superseded_by) == ("published", None)


async def test_a_departure_naming_somebody_who_left_is_trimmed_to_them(session, make_user):
    _, _, johnson, gone, mixed = await _departures(session, make_user)

    await prune(session, apply=True)

    trimmed = await _get(session, mixed.id)
    assert trimmed is not None
    assert trimmed.subject_key == ["gone person"]
    assert await _summary(session, mixed.id) == "Gone Person is no longer listed in the cast."
    restored, still = await _get(session, johnson.id), await _get(session, gone.id)
    assert restored is not None and still is not None
    assert (restored.status, restored.superseded_by) == ("published", None)
    assert (still.status, still.superseded_by) == ("superseded", mixed.id)


async def test_a_departure_by_somebody_who_came_back_stands(session):
    """A newer credit than the departure means they really left and returned."""
    film = await _film(session)
    await _person(session, 1, "Came Back")
    left_at = FIRST_SIGHT + timedelta(days=10)
    await _in_cast(session, film, 1, created=left_at + timedelta(days=5))
    await _card(session, film, "casting", ["came back"], FIRST_SIGHT + timedelta(days=1))
    await _row(session, film, 1, "removed", left_at)
    departure = await _card(session, film, "cast_removed", ["came back"], left_at)
    await session.commit()

    assert await prune(session, apply=True) == []
    assert await _get(session, departure.id) is not None


async def test_a_rise_by_somebody_there_all_along_is_deleted_and_a_casting_trimmed(session):
    """The rise test is the sweep's own (`is_billing_rise`); a trimmed casting is dated by the
    names that remain."""
    film = await _film(session)
    await _person(session, 1, "Always There")
    await _person(session, 2, "New Face")
    await _person(session, 3, "Also Always")
    await _in_cast(session, film, 1)
    await _in_cast(session, film, 2, created=FIRST_SIGHT + timedelta(days=4))
    await _in_cast(session, film, 3)

    rise_at = FIRST_SIGHT + timedelta(days=5)
    await _row(session, film, 1, "added", rise_at)
    alone = await _card(session, film, "casting", ["always there"], rise_at)

    new_at = FIRST_SIGHT + timedelta(days=8)
    burst_at = FIRST_SIGHT + timedelta(days=9)
    await _row(session, film, 2, "added", new_at)
    await _row(session, film, 3, "added", burst_at)
    burst = await _card(session, film, "casting", ["new face", "also always"], burst_at)
    await session.commit()

    await prune(session, apply=True)

    assert await _get(session, alone.id) is None
    trimmed = await _get(session, burst.id)
    assert trimmed is not None
    assert (trimmed.subject_key, trimmed.occurred_at) == (["new face"], new_at)
    assert await _summary(session, burst.id) == "New Face is now listed in the cast."
    assert await prune(session, apply=False) == []


async def test_a_casting_after_a_false_departure_is_judged_without_it(session):
    """Rise, slip, rise: the departure goes, so the second rise has nothing carded before it
    either, as the sweep would have read it."""
    film = await _film(session)
    await _person(session, 1, "Up Down Up")
    await _in_cast(session, film, 1)
    first, slip, second = (FIRST_SIGHT + timedelta(days=d) for d in (5, 10, 15))
    await _row(session, film, 1, "added", first)
    await _row(session, film, 1, "removed", slip)
    await _row(session, film, 1, "added", second)
    cards = [
        await _card(session, film, event_type, ["up down up"], at)
        for event_type, at in (("casting", first), ("cast_removed", slip), ("casting", second))
    ]
    await session.commit()

    corrections = await prune(session, apply=True)

    assert len(corrections) == 3
    for card in cards:
        assert await _get(session, card.id) is None
    assert await prune(session, apply=False) == []


async def test_a_casting_that_followed_a_false_departure_goes_with_it(session):
    """Joined since first sight, slipped, rose: the slip's departure goes and the first casting
    is published again, so the second casting would be one the sweep never publishes."""
    film = await _film(session)
    await _person(session, 1, "Late Joiner")
    await _in_cast(session, film, 1, created=FIRST_SIGHT + timedelta(days=2))
    joined, slip, rose = (FIRST_SIGHT + timedelta(days=d) for d in (5, 10, 15))
    await _row(session, film, 1, "added", joined)
    await _row(session, film, 1, "removed", slip)
    await _row(session, film, 1, "added", rose)
    first = await _card(session, film, "casting", ["late joiner"], joined)
    departure = await _card(session, film, "cast_removed", ["late joiner"], slip)
    first.status, first.superseded_by = "superseded", departure.id
    second = await _card(session, film, "casting", ["late joiner"], rose)
    await session.commit()

    await prune(session, apply=True)

    restored = await _get(session, first.id)
    assert restored is not None and restored.status == "published"
    assert await _get(session, departure.id) is None
    assert await _get(session, second.id) is None
    assert await prune(session, apply=False) == []


async def test_a_card_with_a_story_is_left_alone(session):
    film = await _film(session)
    await _person(session, 1, "Always There")
    await _in_cast(session, film, 1)
    rise_at = FIRST_SIGHT + timedelta(days=5)
    await _row(session, film, 1, "added", rise_at)
    card = await _card(session, film, "casting", ["always there"], rise_at)
    story = Story(
        source="google_news",
        url="https://example.com/casting",
        title="Always There joins",
        film_id=film.id,
        link_status="linked",
        link_confidence=0.9,
        linked_at=rise_at,
    )
    session.add(story)
    await session.flush()
    session.add(EventStory(event_id=card.id, story_id=story.id))
    await session.commit()

    assert await prune(session, apply=True) == []
    assert await _get(session, card.id) is not None


async def test_a_second_run_finds_nothing(session, make_user):
    await _departures(session, make_user)
    await prune(session, apply=True)

    assert await prune(session, apply=False) == []
