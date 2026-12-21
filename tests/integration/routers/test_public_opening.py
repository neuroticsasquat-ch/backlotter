"""NEU-3064: a film reads Released from its **opening** (`catalog.opening`), not before it and
not long after it, on every public surface that names a stage; and the film page carries the
opens line while the opening is ahead.

Dates are set relative to the wall clock because the stage is judged against
`opening_today()`, which reads it. Thirty days either side keeps every case clear of the
Eastern/UTC boundary; the boundary itself is unit-tested with a fixed clock.
"""

from datetime import UTC, datetime, timedelta

import pytest

from tests.fixtures.public import ref
from upmovies.catalog.models import FilmProductionCompany, ProductionCountry

NOW = datetime.now(UTC)
AHEAD = NOW + timedelta(days=30)
PAST = NOW - timedelta(days=30)
COMPANY_ID = 711


@pytest.fixture
def early_and_opened(make_film, add_release_date):
    """The two films every surface is asked about: `Released` with its US wide date ahead
    (the premiere case, Dune: Part Three), and `Post Production` with its US limited date past
    (the frozen case, The Odyssey)."""

    async def _make():
        early = await make_film(
            slug="early", title="Early Film", status="Released", release_date=AHEAD.date()
        )
        await add_release_date(film=early, release_type=3, release_date=AHEAD)
        opened = await make_film(
            slug="opened", title="Opened Film", status="Post Production", release_date=PAST.date()
        )
        await add_release_date(film=opened, release_type=2, release_date=PAST)
        return early, opened

    return _make


# --- the stage on every surface -----------------------------------------------------------


async def test_the_film_page_stage_reads_the_opening(client, early_and_opened):
    early, opened = await early_and_opened()

    assert (await client.get(f"/films/{ref(early)}")).json()["arc_stage"] == "wrapped"
    assert (await client.get(f"/films/{ref(opened)}")).json()["arc_stage"] == "released"


async def test_search_stage_reads_the_opening(client, early_and_opened):
    early, opened = await early_and_opened()

    items = (await client.get("/films/search", params={"q": "Film"})).json()["items"]

    assert {i["ref"]: i["arc_stage"] for i in items} == {
        ref(early): "wrapped",
        ref(opened): "released",
    }


async def test_an_entity_pages_rows_stage_reads_the_opening(
    client, session, make_company, early_and_opened
):
    early, opened = await early_and_opened()
    await make_company(id=COMPANY_ID, name="A Studio")
    for film in (early, opened):
        session.add(FilmProductionCompany(film_id=film.id, company_id=COMPANY_ID))
    await session.commit()

    body = (await client.get(f"/companies/{COMPANY_ID}")).json()

    rows = body["upcoming"] + body["recent"]
    assert {r["ref"]: r["arc_stage"] for r in rows} == {
        ref(early): "wrapped",
        ref(opened): "released",
    }


async def test_an_entity_pages_cards_stage_reads_the_opening(
    client, make_company, add_event, early_and_opened
):
    early, opened = await early_and_opened()
    await make_company(id=COMPANY_ID, name="A Studio")
    for film in (early, opened):
        await add_event(
            film=film, event_type="company_attached", subject_key=[f"company:{COMPANY_ID}"]
        )

    items = (await client.get(f"/companies/{COMPANY_ID}/events")).json()["items"]

    assert {i["film_ref"]: i["arc_stage"] for i in items} == {
        ref(early): "wrapped",
        ref(opened): "released",
    }


async def test_the_grouped_feeds_stage_reads_the_opening(client, add_event, early_and_opened):
    early, opened = await early_and_opened()
    for film in (early, opened):
        await add_event(film=film, created_at=datetime(2026, 6, 3, tzinfo=UTC))

    items = (await client.get("/feed/grouped")).json()["items"]

    assert {i["film_ref"]: i["arc_stage"] for i in items} == {
        ref(early): "wrapped",
        ref(opened): "released",
    }


# --- no opening, and the own-country fallback ---------------------------------------------


async def test_a_released_film_with_no_opening_stays_released(client, make_film, add_release_date):
    """A streaming or premiere-only film keeps TMDB's word: a premiere and a digital date are
    not an opening, and neither is a date in a third country."""
    film = await make_film(
        slug="streamer", title="Streamer", status="Released", origin_country=["FR"]
    )
    await add_release_date(film=film, release_type=1, release_date=AHEAD)  # premiere
    await add_release_date(film=film, release_type=4, release_date=AHEAD)  # digital
    await add_release_date(film=film, iso_3166_1="DE", release_type=3, release_date=AHEAD)

    body = (await client.get(f"/films/{ref(film)}")).json()

    assert body["arc_stage"] == "released"
    assert body["opening"] is None


async def test_a_released_film_with_its_own_countrys_opening_ahead_reads_wrapped(
    client, make_film, add_release_date
):
    film = await make_film(
        slug="blue-hour", title="Blue Hour", status="Released", origin_country=["FR"]
    )
    await add_release_date(film=film, iso_3166_1="FR", release_type=3, release_date=AHEAD)

    assert (await client.get(f"/films/{ref(film)}")).json()["arc_stage"] == "wrapped"


# --- the opens line -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("origin", "rows", "place"),
    [
        pytest.param(["US"], [("US", 3)], None, id="a-us-film-opening-at-home-names-no-place"),
        pytest.param(None, [("US", 3)], None, id="unknown-origin-opening-in-the-us"),
        pytest.param(["IT"], [("US", 3)], "the US", id="a-foreign-film-opening-in-the-us-names-it"),
        pytest.param(["JP"], [("JP", 3)], "Japan", id="an-own-country-opening-uses-its-name"),
        pytest.param(["GB"], [("GB", 2)], "the UK", id="a-country-with-a-prose-form"),
    ],
)
async def test_the_opens_line_names_the_place_unless_a_us_film_opens_at_home(
    client, session, make_film, add_release_date, origin, rows, place
):
    session.add_all(
        [
            ProductionCountry(iso_3166_1="JP", name="Japan"),
            ProductionCountry(iso_3166_1="GB", name="United Kingdom"),
        ]
    )
    await session.commit()
    film = await make_film(
        slug="ahead", title="Ahead", status="Post Production", origin_country=origin
    )
    for iso_3166_1, release_type in rows:
        await add_release_date(
            film=film, iso_3166_1=iso_3166_1, release_type=release_type, release_date=AHEAD
        )

    body = (await client.get(f"/films/{ref(film)}")).json()

    assert body["opening"] == {"date": AHEAD.date().isoformat(), "place": place}


async def test_a_us_opening_beats_an_earlier_one_at_home(client, make_film, add_release_date):
    """Maserati: The Brothers, already open in Italy and opening in the US: the US date is the
    opening, so the film is not yet Released and the line names the US."""
    film = await make_film(
        slug="maserati", title="Maserati", status="Released", origin_country=["IT"]
    )
    await add_release_date(film=film, iso_3166_1="IT", release_type=3, release_date=PAST)
    await add_release_date(film=film, iso_3166_1="US", release_type=3, release_date=AHEAD)

    body = (await client.get(f"/films/{ref(film)}")).json()

    assert body["arc_stage"] == "wrapped"
    assert body["opening"] == {"date": AHEAD.date().isoformat(), "place": "the US"}


@pytest.mark.parametrize(
    ("status", "release_date"),
    [
        pytest.param("Canceled", AHEAD, id="canceled"),
        pytest.param("Post Production", PAST, id="opened"),
    ],
)
async def test_no_opens_line_for_a_canceled_or_opened_film(
    client, make_film, add_release_date, status, release_date
):
    film = await make_film(slug="no-line", title="No Line", status=status)
    await add_release_date(film=film, release_type=3, release_date=release_date)

    assert (await client.get(f"/films/{ref(film)}")).json()["opening"] is None
