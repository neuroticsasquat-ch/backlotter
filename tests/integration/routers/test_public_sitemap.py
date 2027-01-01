from datetime import UTC, date, datetime
from xml.etree import ElementTree

from tests.fixtures.public import ref
from upmovies.config import get_settings

_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}


async def _locs(client, file: str) -> list[str]:
    """The URLs one child file lists, in the file's order."""
    r = await client.get("/sitemap.xml", params={"file": file})
    assert r.status_code == 200
    root = ElementTree.fromstring(r.text)
    return [el.text or "" for el in root.findall("sm:url/sm:loc", _NS)]


async def _index_files(client) -> list[str]:
    """The names of the files the index lists, in its order."""
    r = await client.get("/sitemap.xml")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/xml")
    root = ElementTree.fromstring(r.text)
    prefix = "http://localhost:5173/sitemap.xml?file="
    locs = [el.text or "" for el in root.findall("sm:sitemap/sm:loc", _NS)]
    assert all(loc.startswith(prefix) for loc in locs)
    return [loc.removeprefix(prefix) for loc in locs]


async def test_sitemap_lists_indexed_films_plus_root(client, make_film, add_event):
    shown = await make_film(slug="shown-2026")
    await add_event(film=shown, summary="s", occurred_at=datetime(2025, 5, 1, tzinfo=UTC))
    bare = await make_film(slug="bare-2026")  # no summarized event -> excluded

    r = await client.get("/sitemap.xml?file=films-1")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/xml")

    locs = [*await _locs(client, "pages-1"), *await _locs(client, "films-1")]
    assert "http://localhost:5173/" in locs
    assert f"http://localhost:5173/film/{ref(shown)}" in locs
    assert all(ref(bare) not in (loc or "") for loc in locs)


async def test_sitemap_lastmod_is_a_valid_date(client, make_film, add_event):
    film = await make_film(slug="dated-2026")
    await add_event(film=film, summary="s")

    r = await client.get("/sitemap.xml?file=films-1")
    root = ElementTree.fromstring(r.text)
    lastmods = [el.text for el in root.findall(".//sm:url/sm:lastmod", _NS)]
    assert len(lastmods) == 1
    assert lastmods[0] == date.today().isoformat()


async def test_sitemap_excludes_film_with_only_other_events(client, make_film, add_event):
    other_only = await make_film(slug="otheronly-sitemap-2026")
    await add_event(film=other_only, event_type="other", summary="s")

    r = await client.get("/sitemap.xml?file=films-1")
    assert r.status_code == 404  # the only film is not listed, so the file has no rows
    assert "otheronly-sitemap-2026" not in r.text


async def test_sitemap_uses_overridden_base_url(client, make_film, add_event, monkeypatch):
    """Prove the wiring: when get_settings returns backlotter.com, <loc>s use that origin."""
    film = await make_film(slug="wired-film-2026")
    await add_event(film=film, summary="s")

    base_settings = get_settings()
    monkeypatch.setattr(
        "upmovies.routers.public.get_settings",
        lambda: base_settings.model_copy(update={"public_base_url": "https://backlotter.com"}),
    )

    index = await client.get("/sitemap.xml")
    assert index.status_code == 200
    assert "<loc>https://backlotter.com/sitemap.xml?file=films-1</loc>" in index.text

    locs = [*await _locs(client, "pages-1"), *await _locs(client, "films-1")]
    assert "https://backlotter.com/" in locs
    assert f"https://backlotter.com/film/{ref(film)}" in locs
    assert not any("localhost" in (loc or "") for loc in locs)


# ── entity pages (NEU-1428, EF-17) ────────────────────────────────────────────


async def test_sitemap_lists_entities_that_have_a_film_in_reach(
    client, session, make_film, make_person, make_company, make_collection
):
    """Person, studio and franchise pages join the sitemap when they have something to show —
    the set their own page renders."""
    from tests.fixtures.catalog import add_credit
    from upmovies.catalog.models import FilmProductionCompany

    film = await make_film(slug="in-reach-2026", release_date=date.today())
    await make_person(id=525, name="Christopher Nolan")
    await add_credit(session, film, 525, credit_type="crew", job="Director", department="Directing")
    await make_company(id=174, name="Warner Bros. Pictures")
    session.add(FilmProductionCompany(film_id=film.id, company_id=174))
    await make_collection(id=263, name="The Dark Knight Collection")
    film.collection_id = 263
    await session.commit()

    locs = [
        *await _locs(client, "people-1"),
        *await _locs(client, "studios-1"),
        *await _locs(client, "franchises-1"),
    ]
    assert "http://localhost:5173/person/525-christopher-nolan" in locs
    assert "http://localhost:5173/studio/174-warner-bros-pictures" in locs
    assert "http://localhost:5173/franchise/263-the-dark-knight-collection" in locs


async def test_sitemap_omits_entities_with_nothing_in_reach(
    client, make_person, make_company, make_collection
):
    """A sitemap is a claim that the URLs on it are worth fetching, and a page whose whole
    content is "No upcoming films" is not — so an entity with no film in reach stays off it."""
    await make_person(id=525, name="Christopher Nolan")
    await make_company(id=174, name="Warner Bros. Pictures")
    await make_collection(id=263, name="The Dark Knight Collection")

    # A file with no rows is a 404, which is what says none of the three is listed.
    people = await client.get("/sitemap.xml?file=people-1")
    studios = await client.get("/sitemap.xml?file=studios-1")
    franchises = await client.get("/sitemap.xml?file=franchises-1")
    assert [r.status_code for r in (people, studios, franchises)] == [404, 404, 404]
    assert "/person/525" not in people.text
    assert "/studio/174" not in studios.text
    assert "/franchise/263" not in franchises.text


async def test_sitemap_omits_a_person_tmdb_has_deleted(client, session, make_film, make_person):
    """`/people/{ref}` 404s for a tombstoned person, so listing the URL would submit a dead
    page — the same `_LIVE_PERSON` rule search and the onboarding grid apply."""
    from tests.fixtures.catalog import add_credit

    film = await make_film(slug="tombstone-2026", release_date=date.today())
    await make_person(
        id=525, name="Gone From TMDB", tmdb_missing_at=datetime(2026, 1, 1, tzinfo=UTC)
    )
    await add_credit(session, film, 525, credit_type="crew", job="Director", department="Directing")
    await session.commit()

    r = await client.get("/sitemap.xml?file=people-1")
    assert r.status_code == 404
    assert "/person/525" not in r.text


async def test_sitemap_omits_an_entity_whose_films_are_past_the_window(
    client, session, make_film, make_company
):
    """The page's own bound (D-46): a studio whose only film left the alert window renders
    empty, so it leaves the sitemap with it."""
    from datetime import timedelta

    from upmovies.catalog.models import FilmProductionCompany

    film = await make_film(slug="ancient-2026", release_date=date.today() - timedelta(days=366))
    await make_company(id=174, name="Warner Bros. Pictures")
    session.add(FilmProductionCompany(film_id=film.id, company_id=174))
    await session.commit()

    r = await client.get("/sitemap.xml?file=studios-1")
    assert r.status_code == 404
    assert "/studio/174" not in r.text


async def test_sitemap_ignores_follower_only_cards(client, make_film, add_event):
    """NEU-3066, D-2: a film whose only cards are follower-only is not listed, and such a card
    does not move another film's `lastmod` — the film page would not show it."""
    only_studio = await make_film(slug="only-studio-2026")
    await add_event(film=only_studio, event_type="company_attached", provenance="catalog")
    dated = await make_film(slug="dated-studio-2026")
    await add_event(
        film=dated,
        event_type="release_date",
        provenance="catalog",
        created_at=datetime(2026, 6, 1, tzinfo=UTC),
    )
    await add_event(
        film=dated,
        event_type="collection_attached",
        provenance="catalog",
        created_at=datetime(2026, 6, 9, tzinfo=UTC),
    )

    root = ElementTree.fromstring((await client.get("/sitemap.xml?file=films-1")).text)
    lastmods = {
        url.findtext("sm:loc", namespaces=_NS): url.findtext("sm:lastmod", namespaces=_NS)
        for url in root.findall(".//sm:url", _NS)
    }

    assert all(ref(only_studio) not in (loc or "") for loc in lastmods)
    assert lastmods[f"http://localhost:5173/film/{ref(dated)}"] == "2026-06-01"


# ── the index and its files (NEU-3459) ────────────────────────────────────────


async def test_a_section_splits_into_files_of_the_limit(client, session, make_film, monkeypatch):
    """Five people at two a file: three files in id order, each person in exactly one."""
    from tests.fixtures.catalog import add_credit

    monkeypatch.setattr("upmovies.public.sitemap.SITEMAP_MAX_URLS", 2)
    film = await make_film(slug="ensemble-2026", release_date=date.today())
    for person_id in (50, 10, 40, 20, 30):
        await add_credit(session, film, person_id, credit_type="cast")
    await session.commit()

    files = [f for f in await _index_files(client) if f.startswith("people-")]
    assert files == ["people-1", "people-2", "people-3"]

    def urls(*ids: int) -> list[str]:
        return [f"http://localhost:5173/person/{i}-person-{i}" for i in ids]

    assert await _locs(client, "people-1") == urls(10, 20)
    assert await _locs(client, "people-2") == urls(30, 40)
    assert await _locs(client, "people-3") == urls(50)
    assert (await client.get("/sitemap.xml?file=people-4")).status_code == 404


async def test_films_split_in_tmdb_id_order(client, make_film, add_event, monkeypatch):
    """By TMDB id, not by slug: a slug is nullable, so it is not an order a slice can rest on."""
    films = [await make_film(slug=slug) for slug in ("c-2026", "b-2026", "a-2026")]
    for film in films:
        await add_event(film=film, summary="s")
    films.sort(key=lambda film: film.tmdb_id)
    monkeypatch.setattr("upmovies.public.sitemap.SITEMAP_MAX_URLS", 2)

    assert await _index_files(client) == ["pages-1", "films-1", "films-2"]
    expected = [f"http://localhost:5173/film/{ref(film)}" for film in films]
    assert await _locs(client, "films-1") == expected[:2]
    assert await _locs(client, "films-2") == expected[2:]


async def test_the_static_addresses_are_listed_once_across_every_file(
    client, session, make_film, add_event
):
    from tests.fixtures.catalog import add_credit

    film = await make_film(slug="listed-2026", release_date=date.today())
    await add_event(film=film, summary="s")
    await add_credit(session, film, 525, credit_type="cast")
    await session.commit()

    files = await _index_files(client)
    assert files == ["pages-1", "films-1", "people-1"]
    static = [f"http://localhost:5173{path}" for path in ("/", "/calendar", "/calendar/at-home")]
    assert await _locs(client, "pages-1") == static
    every = [loc for file in files for loc in await _locs(client, file)]
    assert [every.count(loc) for loc in static] == [1, 1, 1]


async def test_a_file_that_does_not_exist_is_a_404(client):
    """With nothing in the catalog the index names the static file alone, and every other name,
    well formed or not, is a 404 rather than an empty file. `people-9999` is the furthest slice
    a name can ask for."""
    assert await _index_files(client) == ["pages-1"]
    for file in ("nope-1", "people-0", "pages-2", "", "franchises-1", "people-9999"):
        r = await client.get("/sitemap.xml", params={"file": file})
        assert r.status_code == 404, file
