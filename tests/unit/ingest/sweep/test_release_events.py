"""How a release-date body names its market (NEU-3067). The sweep's DB half is in
`tests/integration/ingest/sweep/test_release_events.py`."""

from datetime import UTC, date, datetime
from uuid import uuid4

import pytest

from upmovies.ingest.sweep.release_events import ReleaseDateMove, market_name, render_change


@pytest.mark.parametrize(
    ("code", "catalog_name", "expected"),
    [
        # "USA" is the title-parenthetical form; the sentence keeps "US".
        ("US", "United States of America", "US"),
        ("US", None, "US"),
        ("IN", "India", "India"),
        # The short forms `country_display_name` already carries.
        ("GB", "United Kingdom", "UK"),
        # No stored name: the code, never an error and never a dropped change.
        ("PH", None, "PH"),
    ],
)
def test_market_name(code, catalog_name, expected):
    assert market_name(code, catalog_name) == expected


def test_render_change_names_the_market_and_keeps_the_code():
    move = ReleaseDateMove(
        film_id=uuid4(),
        iso_3166_1="IN",
        release_type=3,
        previous_date=None,
        new_date=date(2026, 8, 14),
        change="set",
        changed_at=datetime(2026, 8, 1, tzinfo=UTC),
        country_name="India",
    )

    change = render_change(move)

    assert (change.region, change.market_name, change.label) == ("IN", "India", "wide")
