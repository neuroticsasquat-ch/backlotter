"""Classifying one `catalog.film_field_change` row into an event, with no DB in sight.

The rules this pins are the ones a reader of the ticket would check first: which fields card
at all, and that a status TMDB may add tomorrow is ignored rather than carded under a body
nobody wrote.
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from upmovies.ingest.sweep.field_events import (
    TRACKED_FIELDS,
    TrackedChange,
    classify_field_change,
    hold_production_starts,
)
from upmovies.synthesize.deterministic import StatusChanged

NOW = datetime(2026, 12, 16, 7, 30, tzinfo=UTC)
HOLD = 72


def test_the_primary_release_date_no_longer_cards_here():
    # NEU-1121: `film.release_date` is TMDB's earliest release in any country of any type,
    # while the page lists US-or-origin theatrical dates — so carding it named dates the page
    # never showed. Displayable dates card from `film_release_date_change` instead.
    assert classify_field_change("release_date", None, "2026-08-14") is None
    assert classify_field_change("release_date", "2026-08-14", "2026-11-20") is None
    assert "release_date" not in TRACKED_FIELDS


def test_status_into_production_is_a_production_start():
    carded = classify_field_change("status", "Planned", "In Production")

    assert carded is not None
    assert carded.event_type == "production_start"
    assert carded.change == StatusChanged(new_status="In Production")


def test_status_into_post_production_is_a_production_wrap():
    carded = classify_field_change("status", "In Production", "Post Production")

    assert carded is not None
    assert carded.event_type == "production_wrap"


def test_status_into_canceled_is_a_cancellation():
    """EF-6: the beat entity followers most want, and the one member of the mapping that is
    not a production milestone."""
    carded = classify_field_change("status", "Planned", "Canceled")

    assert carded is not None
    assert carded.event_type == "canceled"
    assert carded.change == StatusChanged(new_status="Canceled")


def test_a_film_cancelled_from_post_production_cards_the_same_way():
    """Cancellation is terminal whatever it interrupts — the transition it arrives from is not
    part of the rule."""
    carded = classify_field_change("status", "Post Production", "Canceled")

    assert carded is not None
    assert carded.event_type == "canceled"


def test_an_uncancellation_cards_nothing():
    """A `Canceled -> Planned` reversal is TMDB correcting itself, and `Planned` is not a beat
    in its own right — so the reversal is silent, and the re-cancellation that may follow it
    finds the original card (`_already_carded`)."""
    assert classify_field_change("status", "Canceled", "Planned") is None


def test_other_status_transitions_do_not_card():
    # Released is a real transition with no event type in scope; an unknown one is new data
    # from TMDB, and both are dropped rather than guessed at.
    assert classify_field_change("status", "Post Production", "Released") is None
    assert classify_field_change("status", "Planned", "In Limbo") is None


def test_untracked_fields_do_not_card():
    assert classify_field_change("title", "Old", "New") is None
    assert classify_field_change("runtime", 90, 120) is None


# --- moves back into production (NEU-3077, D-3) ---------------------------------


@pytest.mark.parametrize("old", ["Post Production", "Released"])
def test_a_move_back_into_production_is_not_a_start(old):
    """TMDB correcting a status, not shooting beginning. A rule about what the change means,
    so it holds whatever the hold is set to."""
    assert classify_field_change("status", old, "In Production") is None


@pytest.mark.parametrize("old", ["Rumored", "Canceled", None])
def test_a_move_into_production_from_anything_else_is_a_start(old):
    carded = classify_field_change("status", old, "In Production")

    assert carded is not None
    assert carded.event_type == "production_start"


# --- the hold on production starts (NEU-3077) ------------------------------------

_ids = iter(range(1, 10_000))


def _status(film_id: UUID, old: str | None, new: str, *, hours_ago: float) -> TrackedChange:
    return TrackedChange(
        id=next(_ids),
        film_id=film_id,
        field="status",
        old_value=old,
        new_value=new,
        changed_at=NOW - timedelta(hours=hours_ago),
    )


def _split(changes: list[TrackedChange], hours: int = HOLD):
    return hold_production_starts(changes, now=NOW, quarantine_hours=hours)


def test_a_start_inside_the_hold_is_held():
    start = _status(uuid4(), "Planned", "In Production", hours_ago=71)

    assert _split([start]) == ([], [start])


def test_a_start_that_has_stood_for_the_hold_is_eligible():
    # `<=`, so it lands on the pass it turns eligible.
    start = _status(uuid4(), "Planned", "In Production", hours_ago=72)

    assert _split([start]) == ([start], [])


def test_a_start_undone_inside_the_hold_never_becomes_eligible():
    film = uuid4()
    start = _status(film, "Planned", "In Production", hours_ago=100)
    undone = _status(film, "In Production", "Planned", hours_ago=90)

    assert _split([start, undone]) == ([undone], [start])


def test_a_start_overtaken_by_a_wrap_is_held_and_the_wrap_is_not():
    film = uuid4()
    start = _status(film, "Planned", "In Production", hours_ago=100)
    wrap = _status(film, "In Production", "Post Production", hours_ago=1)

    assert _split([start, wrap]) == ([wrap], [start])


def test_a_second_start_waits_out_its_own_hold():
    """In Production → Planned → In Production: the status matches again, but the film has
    been in production for less than the hold, so neither start is eligible yet. The first
    one never will be."""
    film = uuid4()
    first = _status(film, "Planned", "In Production", hours_ago=150)
    undone = _status(film, "In Production", "Planned", hours_ago=140)
    second = _status(film, "Planned", "In Production", hours_ago=10)

    assert _split([first, undone, second]) == ([undone], [first, second])

    later = hold_production_starts(
        [first, undone, second], now=NOW + timedelta(hours=62), quarantine_hours=HOLD
    )
    assert later == ([undone, second], [first])


def test_later_means_the_loaders_order_on_a_shared_timestamp():
    """Two changes stamped in one TMDB pass are ordered by id, as the loader orders them."""
    film = uuid4()
    start = _status(film, "Planned", "In Production", hours_ago=100)
    undone = _status(film, "In Production", "Planned", hours_ago=100)

    assert _split([start, undone]) == ([undone], [start])


def test_another_films_change_does_not_end_a_start():
    start = _status(uuid4(), "Planned", "In Production", hours_ago=100)
    other = _status(uuid4(), "In Production", "Planned", hours_ago=1)

    assert _split([start, other]) == ([start, other], [])


def test_wraps_cancellations_and_non_beats_are_never_held():
    film = uuid4()
    changes = [
        _status(film, "Planned", "Canceled", hours_ago=1),
        _status(uuid4(), "In Production", "Post Production", hours_ago=1),
        _status(uuid4(), "Post Production", "Released", hours_ago=1),
        _status(uuid4(), "Post Production", "In Production", hours_ago=1),
    ]

    assert _split(changes) == (changes, [])


def test_a_zero_hold_holds_nothing():
    film = uuid4()
    start = _status(film, "Planned", "In Production", hours_ago=1)
    undone = _status(film, "In Production", "Planned", hours_ago=0)

    assert _split([start, undone], hours=0) == ([start, undone], [])
