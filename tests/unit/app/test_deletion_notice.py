"""The deletion notice's pure parts (NEU-2599, AM-19): the date it states and the link it
gives. The send itself is asserted end to end in `tests/integration/routers/test_deletion.py`."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from upmovies.app.services.account_service import login_url
from upmovies.app.services.deletion_service import purge_date_label
from upmovies.config import get_settings


def test_the_purge_date_is_the_utc_day_only():
    """Late evening in New York is already the next day in UTC, and the label is that day,
    with no time of day in it."""
    instant = datetime(2026, 12, 13, 22, 30, tzinfo=ZoneInfo("America/New_York"))
    assert purge_date_label(instant) == "Monday, December 14, 2026"


def test_a_single_digit_day_is_not_zero_padded():
    assert purge_date_label(datetime(2027, 1, 4, 12, tzinfo=UTC)) == "Monday, January 4, 2027"


def test_the_login_link_is_on_the_public_base_url():
    settings = get_settings().model_copy(update={"public_base_url": "https://app.example.com/"})
    assert login_url(settings) == "https://app.example.com/login"
