"""Reading a TMDB credit's creation time from its id, and the rise rule that reads it
(NEU-3078, D-3078.5, D-3078.6)."""

from datetime import UTC, datetime, timedelta

from upmovies.catalog.credit_ids import credit_created_at, joined_at
from upmovies.ingest.sweep.credit_events import RISE_GRACE, is_billing_rise

OBSERVED = datetime(2026, 11, 1, tzinfo=UTC)
LONG_AGO = OBSERVED - timedelta(days=200)


def test_a_known_id_reads_as_its_creation_time():
    # The first eight hex digits, 0x5ed7c6f1, are Unix seconds.
    assert credit_created_at("5ed7c6f14d2fd200201d1c7f") == datetime(
        2020, 6, 3, 15, 51, 13, tzinfo=UTC
    )


def test_an_id_of_another_form_is_unknown():
    assert credit_created_at("c-1-100-cast") is None
    assert credit_created_at("5ed7c6f14d2fd200201d1c7") is None  # 23 digits
    assert credit_created_at("") is None


def test_several_credits_are_dated_by_the_oldest_readable_one():
    older, newer = "5ed7c6f14d2fd200201d1c7f", "65000000aaaaaaaaaaaaaaaa"
    assert joined_at([newer, "not-an-id", older]) == credit_created_at(older)
    assert joined_at(["not-an-id"]) is None


def _rise(**overrides):
    kwargs = {
        "carded_before": False,
        "changed_at": OBSERVED + timedelta(days=10),
        "observed_at": OBSERVED,
        "joined_at": LONG_AGO,
    }
    return is_billing_rise(**{**kwargs, **overrides})


def test_somebody_in_the_cast_before_first_sight_rising_is_a_billing_move():
    assert _rise() is True


def test_somebody_who_joined_since_first_sight_is_news():
    assert _rise(joined_at=OBSERVED + timedelta(days=3)) is False


def test_a_credit_created_inside_the_grace_before_first_sight_is_news():
    assert _rise(joined_at=OBSERVED - RISE_GRACE + timedelta(hours=1)) is False


def test_a_returning_departure_is_news():
    assert _rise(carded_before=True) is False


def test_an_admission_row_is_news():
    assert _rise(changed_at=OBSERVED) is False


def test_an_unreadable_id_or_an_unobserved_film_is_news():
    assert _rise(joined_at=None) is False
    assert _rise(observed_at=None) is False
