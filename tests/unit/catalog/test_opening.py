from datetime import UTC, date, datetime

import pytest

from upmovies.catalog.opening import opening_today


@pytest.mark.parametrize(
    ("now", "eastern_day"),
    [
        # 02:00 UTC is still the previous evening in New York, in winter (EST, UTC-5) ...
        (datetime(2026, 12, 18, 2, 0, tzinfo=UTC), date(2026, 12, 17)),
        # ... and in summer (EDT, UTC-4).
        (datetime(2026, 7, 17, 2, 0, tzinfo=UTC), date(2026, 7, 16)),
        # Past the offset, the two days agree.
        (datetime(2026, 12, 18, 6, 0, tzinfo=UTC), date(2026, 12, 18)),
    ],
)
def test_opening_today_is_the_us_eastern_day(now, eastern_day):
    assert opening_today(now) == eastern_day
