"""`GET /people/{ref}` — the person page (NEU-1418, D-1416.6).

Two lists, and between them exactly what following this person would reach: the films inside
the alert window, each filed by the date its row shows (NEU-3070). The back catalogue is
absent by design, so the assertions that matter most here are the ones about what is *not*
returned.
"""

from datetime import UTC, date, datetime, timedelta

from tests.fixtures.catalog import add_credit
from tests.fixtures.sql import count_statements

TODAY = datetime.now(tz=UTC).date()
MAX_AGE_DAYS = 365
"""`PROVIDER_POLL_MAX_AGE_DAYS`' default, which the `recent` list's window rides on."""


async def test_the_page_answers_its_canonical_ref(client, make_person):
    """The ref resolves on the leading id and the response carries the canonical spelling —
    the client redirects when the two differ, exactly as the film page does."""
    await make_person(id=525, name="Christopher Nolan", known_for_department="Directing")

    for ref in ("525", "525-anything-at-all", "525-christopher-nolan"):
        r = await client.get(f"/people/{ref}")
        assert r.status_code == 200, f"ref={ref!r} → {r.status_code}"
        assert r.json()["ref"] == "525-christopher-nolan"


async def test_the_header_carries_what_tmdb_holds(client, session, make_person):
    person = await make_person(id=525, name="Christopher Nolan", known_for_department="Directing")
    person.birthday = date(1970, 7, 30)
    person.deathday = None
    await session.commit()

    body = (await client.get("/people/525")).json()
    assert body["id"] == 525
    assert body["name"] == "Christopher Nolan"
    assert body["profile_path"] == "/p.jpg"
    assert body["known_for_department"] == "Directing"
    assert body["birthday"] == "1970-07-30"
    assert body["deathday"] is None


async def test_an_unknown_person_is_404(client):
    assert (await client.get("/people/999")).status_code == 404


async def test_a_ref_that_does_not_lead_with_an_id_is_404(client, make_person):
    await make_person(id=525, name="Christopher Nolan")

    assert (await client.get("/people/christopher-nolan")).status_code == 404


async def test_a_tombstoned_person_is_404(client, make_person):
    """TMDB has deleted them, so nothing will ever be ingested against them again and a follow
    would be dead the day it was made — the same rule `/people/search` applies."""
    await make_person(
        id=525, name="Gone From TMDB", tmdb_missing_at=datetime(2026, 1, 1, tzinfo=UTC)
    )

    assert (await client.get("/people/525")).status_code == 404


async def test_person_search_still_routes(client, make_person):
    """`/people/search` and `/people/popular` are literal paths registered before `{ref}`, and
    a page route that swallowed them would take the follow affordance down with it."""
    await make_person(id=525, name="Christopher Nolan")

    assert (await client.get("/people/search", params={"q": "nolan"})).status_code == 200
    assert (await client.get("/people/popular")).status_code == 200


# ── the two lists ─────────────────────────────────────────────────────────────


async def test_films_split_into_upcoming_and_recent_and_never_both(
    client, session, make_person, make_film
):
    """Between them the two lists are the alert window, split on the date each row shows. A film
    is in one or the other, and a film past the window is in neither — that set is exactly what
    a follow can reach (D-46)."""
    await make_person(id=525, name="Christopher Nolan")
    upcoming = await make_film(
        slug="upcoming", title="Upcoming", release_date=TODAY + timedelta(days=30)
    )
    recent = await make_film(slug="recent", title="Recent", release_date=TODAY - timedelta(days=30))
    old = await make_film(
        slug="old", title="Old", release_date=TODAY - timedelta(days=MAX_AGE_DAYS + 1)
    )
    for film in (upcoming, recent, old):
        await add_credit(
            session, film, 525, credit_type="crew", job="Director", department="Directing"
        )
    await session.commit()

    body = (await client.get("/people/525")).json()
    assert [i["film"]["title"] for i in body["upcoming"]] == ["Upcoming"]
    assert [i["film"]["title"] for i in body["recent"]] == ["Recent"]


async def test_a_film_is_filed_by_the_date_its_row_shows(
    client, session, make_person, make_film, add_release_date
):
    """The studio and franchise pages' split, which this page shares (`_split_film_rows`,
    NEU-3070 D-3, D-4): a film open abroad with its US date ahead is upcoming, one whose US date
    has passed is recent though its primary date is ahead, an undated Released film is last in
    recent, and undated films run Wrapped, Shooting, In development after the dated ones."""
    await make_person(id=525, name="Christopher Nolan")
    abroad = await make_film(
        slug="open-abroad", title="Open Abroad", release_date=TODAY - timedelta(days=10)
    )
    await add_release_date(
        film=abroad,
        release_date=datetime.combine(TODAY + timedelta(days=30), datetime.min.time(), UTC),
    )
    opened = await make_film(
        slug="opened-here", title="Opened Here", release_date=TODAY + timedelta(days=30)
    )
    await add_release_date(
        film=opened,
        release_date=datetime.combine(TODAY - timedelta(days=10), datetime.min.time(), UTC),
    )
    films = [
        abroad,
        opened,
        await make_film(slug="out", title="Out", status="Released", release_date=None),
        await make_film(slug="planned", title="Planned", status="Planned", release_date=None),
        await make_film(
            slug="wrapped", title="Wrapped", status="Post Production", release_date=None
        ),
    ]
    for film in films:
        await add_credit(
            session, film, 525, credit_type="crew", job="Director", department="Directing"
        )
    await session.commit()

    body = (await client.get("/people/525")).json()
    assert [i["film"]["title"] for i in body["upcoming"]] == ["Open Abroad", "Wrapped", "Planned"]
    assert [i["film"]["title"] for i in body["recent"]] == ["Opened Here", "Out"]


async def test_a_row_carries_its_own_title_parenthetical_parts(
    client, session, make_person, make_film, attach_countries
):
    """NEU-3050: the feed names a film as title plus parenthetical, and this page's rows name
    the same films, so each row ships the same four parts the feed row does. Two films, one of
    them bare of country and year, so a row that borrowed its neighbour's parts would fail
    here — and one in each list, because `recent` is built by the same code as `upcoming` only
    for as long as it is. The director is the page's own person: the feed does not drop a name
    for being the reader's subject, and neither does this."""
    await make_person(id=525, name="Christopher Nolan")
    full = await make_film(
        slug="full", title="Full", status="Released", release_date=TODAY - timedelta(days=30)
    )
    await attach_countries(full, [("GB", "United Kingdom"), ("US", "United States of America")])
    await add_credit(session, full, 525, credit_type="crew", job="Director", department="Directing")
    bare = await make_film(slug="bare", title="Bare", status="Planned", release_date=None)
    await add_credit(session, bare, 525, credit_type="cast", credit_order=0)
    await session.commit()

    body = (await client.get("/people/525")).json()
    (recent,) = (row["film"] for row in body["recent"])
    (upcoming,) = (row["film"] for row in body["upcoming"])

    assert recent["title"] == "Full"
    assert recent["production_countries"] == ["UK", "USA"]  # display forms, sorted
    assert recent["directors"] == ["Christopher Nolan"]
    assert recent["release_year"] == (TODAY - timedelta(days=30)).year
    assert recent["arc_stage"] == "released"
    # A cast credit is not a director credit, and there is nothing else to show but the stage.
    assert upcoming["title"] == "Bare"
    assert upcoming["production_countries"] == []
    assert upcoming["directors"] == []
    assert upcoming["release_year"] is None
    assert upcoming["arc_stage"] == "in_development"


async def test_the_parenthetical_parts_are_batched_over_the_pages_films(
    client, session, make_person, make_film, attach_countries
):
    """One country query and one director query per page, however many films it lists. The
    page's own credit query reads `film_credit` too, which is the other one counted."""
    await make_person(id=525, name="Christopher Nolan")
    for n in range(3):
        film = await make_film(slug=f"batched-{n}", title=f"Batched {n}", release_date=None)
        await attach_countries(film, [("FR", "France")])
        await add_credit(
            session, film, 525, credit_type="crew", job="Director", department="Directing"
        )
    await session.commit()

    with count_statements("film_production_country", "film_credit") as counts:
        body = (await client.get("/people/525")).json()

    assert len(body["upcoming"]) == 3
    assert counts == {"film_production_country": 1, "film_credit": 2}


async def test_a_writer_director_is_one_row_with_two_credits(
    client, session, make_person, make_film
):
    """The page reads "Director · Writer" off one row, so the credits are listed rather than
    folded. The order survives the tier rank EF-1 deleted: seed grade first, then billing,
    then job, which ties these two and breaks it alphabetically the right way round."""
    await make_person(id=525, name="Christopher Nolan")
    film = await make_film(slug="both", title="Both", release_date=None)
    await add_credit(session, film, 525, credit_type="crew", job="Director", department="Directing")
    await add_credit(session, film, 525, credit_type="crew", job="Screenplay", department="Writing")
    await session.commit()

    (row,) = (await client.get("/people/525")).json()["upcoming"]
    assert [c["job"] for c in row["credits"]] == ["Director", "Screenplay"]
    assert "tier" not in row
    assert all("tier" not in c for c in row["credits"])


async def test_every_credit_is_listed_without_a_tier(client, session, make_person, make_film):
    """EF-1 and EF-2: a follow reaches every credit, so there is no cut for a badge to name and
    no row the page has to qualify. The 12th-billed film is the one that used to be reachable
    only at `any`, and it is listed on the same terms as the lead role."""
    await make_person(id=525, name="An Actor")
    lead = await make_film(slug="lead", title="Lead", release_date=None)
    supporting = await make_film(slug="supporting", title="Supporting", release_date=None)
    minor = await make_film(slug="minor", title="Minor", release_date=None)
    await add_credit(session, lead, 525, credit_type="cast", credit_order=0)
    await add_credit(session, supporting, 525, credit_type="cast", credit_order=3)
    await add_credit(session, minor, 525, credit_type="cast", credit_order=11)
    await session.commit()

    rows = (await client.get("/people/525")).json()["upcoming"]
    assert {r["film"]["title"] for r in rows} == {"Lead", "Supporting", "Minor"}
    assert all("tier" not in r for r in rows)


async def test_a_films_credits_read_director_then_seed_grade_then_the_rest(
    client, session, make_person, make_film
):
    """`_ordered_credits`'s rule now that the tier rank is gone: director, then the rest of
    seed grade, then everything else, with billing ordering each band.

    The 2nd-billed cast credit is the case that fixes the rule rather than inheriting it — the
    old tier rank folded it in with the director under `lead` and let `credit_order` put it
    first, so a director who acted in their own film was billed above their own directing
    credit while one billed 4th was not. The gaffer proves the third band is still below an
    unbilled seed role."""
    await make_person(id=525, name="A Busy Person")
    film = await make_film(slug="busy", title="Busy", release_date=None)
    await add_credit(session, film, 525, credit_type="crew", job="Gaffer", department="Lighting")
    await add_credit(session, film, 525, credit_type="cast", credit_order=2)
    await add_credit(session, film, 525, credit_type="crew", job="Screenplay", department="Writing")
    await add_credit(session, film, 525, credit_type="crew", job="Director", department="Directing")
    await session.commit()

    (row,) = (await client.get("/people/525")).json()["upcoming"]
    assert [(c["credit_type"], c["job"], c["credit_order"]) for c in row["credits"]] == [
        ("crew", "Director", None),
        ("cast", None, 2),
        ("crew", "Screenplay", None),
        ("crew", "Gaffer", None),
    ]


async def test_a_row_cites_the_date_the_film_page_shows(
    client, session, make_person, make_film, add_release_date
):
    """`headline_release`, not `catalog.film.release_date` — the film row's rule
    (NEU-1397), inherited by sharing its shape rather than restated."""
    await make_person(id=525, name="Christopher Nolan")
    film = await make_film(slug="dated", title="Dated", release_date=TODAY + timedelta(days=30))
    await add_release_date(
        film=film,
        release_date=datetime(TODAY.year + 1, 5, 1, tzinfo=UTC),
        release_type=3,
    )
    await add_credit(session, film, 525, credit_type="crew", job="Director", department="Directing")
    await session.commit()

    (row,) = (await client.get("/people/525")).json()["upcoming"]
    assert row["film"]["headline_release"]["date"] == f"{TODAY.year + 1}-05-01"
    assert row["film"]["ref"] == f"{film.tmdb_id}-dated"


async def test_a_person_with_nothing_in_reach_gets_two_empty_lists(client, make_person):
    """An empty page is a real answer — the client renders its one line (NEU-3070 D-9) — and is
    not the same as a 404."""
    await make_person(id=525, name="Nobody Yet")

    body = (await client.get("/people/525")).json()
    assert body["upcoming"] == []
    assert body["recent"] == []
