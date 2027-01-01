"""Unit tests: the sitemap renderers and the child-file names (NEU-3459).

These tests are pure (no DB, no settings) — they prove what each file holds for any given
base_url, including the prod value, and that no file can pass the protocol's 50,000 URLs.
"""

from datetime import UTC, datetime
from xml.etree import ElementTree

import pytest

from upmovies.public.service import SitemapEntity, SitemapFilm
from upmovies.public.sitemap import (
    SITEMAP_MAX_URLS,
    parse_sitemap_file,
    render_sitemap_entities,
    render_sitemap_films,
    render_sitemap_index,
    render_sitemap_pages,
)

_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}

_LASTMOD = datetime(2025, 6, 1, 12, 0, 0, tzinfo=UTC)

_BASE = "https://backlotter.com"


def _locs(xml_text: str) -> list[str | None]:
    root = ElementTree.fromstring(xml_text)
    assert root.tag == f"{{{_NS['sm']}}}urlset"
    return [el.text for el in root.findall("sm:url/sm:loc", _NS)]


def _index_locs(xml_text: str) -> list[str | None]:
    root = ElementTree.fromstring(xml_text)
    assert root.tag == f"{{{_NS['sm']}}}sitemapindex"
    return [el.text for el in root.findall("sm:sitemap/sm:loc", _NS)]


# ── the index ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("count", "files"),
    [(0, 0), (1, 1), (50_000, 1), (50_001, 2), (131_604, 3)],
)
def test_index_names_one_file_per_50_000_rows(count: int, files: int):
    locs = _index_locs(
        render_sitemap_index(_BASE, {"films": 0, "people": count, "studios": 0, "franchises": 0})
    )
    assert locs == [
        f"{_BASE}/sitemap.xml?file=pages-1",
        *(f"{_BASE}/sitemap.xml?file=people-{n}" for n in range(1, files + 1)),
    ]


def test_index_lists_the_sections_in_order_and_skips_an_empty_one():
    """Production's shape on 2027-01-01, less the studios."""
    counts = {"franchises": 613, "studios": 0, "people": 131_604, "films": 3_262}
    assert _index_locs(render_sitemap_index(f"{_BASE}/", counts)) == [
        f"{_BASE}/sitemap.xml?file={name}"
        for name in ("pages-1", "films-1", "people-1", "people-2", "people-3", "franchises-1")
    ]


def test_index_entries_carry_no_lastmod():
    counts = {"films": 1, "people": 1, "studios": 1, "franchises": 1}
    assert "lastmod" not in render_sitemap_index(_BASE, counts)


# ── the file names ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("file", "parsed"),
    [
        ("pages-1", ("pages", 1)),
        ("films-1", ("films", 1)),
        ("people-3", ("people", 3)),
        ("studios-10", ("studios", 10)),
        ("franchises-1", ("franchises", 1)),
    ],
)
def test_parse_sitemap_file_accepts_a_name(file: str, parsed: tuple[str, int]):
    assert parse_sitemap_file(file) == parsed


@pytest.mark.parametrize(
    "file",
    [
        "",
        "people",
        "people-",
        "people-0",
        "people-01",
        "people--1",
        "people-1 ",
        "people-1\n",
        "people-١",  # a digit to `\d`, not to the grammar
        "People-1",
        "nope-1",
        "pages-2",  # the static addresses are one file
        # Past any file there could be, and past what Postgres or `int()` would take.
        "people-10000",
        "people-" + "9" * 5_000,
    ],
)
def test_parse_sitemap_file_refuses_anything_else(file: str):
    assert parse_sitemap_file(file) is None


# ── the files ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("base_url", ["https://backlotter.com/", "https://backlotter.com"])
def test_pages_file_lists_the_static_addresses(base_url: str):
    """The root keeps its trailing slash, and a slash on the base never doubles."""
    xml = render_sitemap_pages(base_url)
    assert _locs(xml) == [f"{_BASE}/", f"{_BASE}/calendar", f"{_BASE}/calendar/at-home"]
    assert "lastmod" not in xml


@pytest.mark.parametrize("base_url", ["https://backlotter.com/", "https://backlotter.com"])
def test_films_file_lists_film_pages_with_lastmod(base_url: str):
    films = [
        SitemapFilm(ref="1-film-one", lastmod=_LASTMOD),
        SitemapFilm(ref="945961-alien-romulus", lastmod=_LASTMOD),
    ]
    xml = render_sitemap_films(base_url, films)
    assert _locs(xml) == [f"{_BASE}/film/1-film-one", f"{_BASE}/film/945961-alien-romulus"]
    lastmods = ElementTree.fromstring(xml).findall("sm:url/sm:lastmod", _NS)
    assert [el.text for el in lastmods] == ["2025-06-01", "2025-06-01"]


@pytest.mark.parametrize("base_url", ["https://backlotter.com/", "https://backlotter.com"])
def test_entities_file_lists_entity_pages_without_lastmod(base_url: str):
    """Person, studio and franchise pages sit on the frontend's own route segments — EF-19's
    on-screen vocabulary, not the code's `company` / `collection`. An entity page's freshness is
    not a timestamp this schema holds, and an invented `lastmod` teaches the crawler to ignore
    the field — so only the film rows carry one."""
    entities = [
        SitemapEntity(path="person", ref="525-christopher-nolan"),
        SitemapEntity(path="studio", ref="174-warner-bros-pictures"),
        SitemapEntity(path="franchise", ref="263-the-dark-knight-collection"),
    ]
    xml = render_sitemap_entities(base_url, entities)
    assert _locs(xml) == [
        f"{_BASE}/person/525-christopher-nolan",
        f"{_BASE}/studio/174-warner-bros-pictures",
        f"{_BASE}/franchise/263-the-dark-knight-collection",
    ]
    assert "lastmod" not in xml


def test_a_file_refuses_more_than_the_limit():
    """A file over the limit is a 500 we hear about, not one search engines drop in silence."""
    assert SITEMAP_MAX_URLS == 50_000
    film = SitemapFilm(ref="1-film-one", lastmod=_LASTMOD)
    entity = SitemapEntity(path="person", ref="525-christopher-nolan")

    assert render_sitemap_entities(_BASE, [entity] * 50_000).count("<loc>") == 50_000
    with pytest.raises(ValueError, match="50001"):
        render_sitemap_entities(_BASE, [entity] * 50_001)
    with pytest.raises(ValueError, match="50001"):
        render_sitemap_films(_BASE, [film] * 50_001)


def test_the_pages_file_is_held_to_the_limit_too(monkeypatch):
    monkeypatch.setattr("upmovies.public.sitemap.SITEMAP_MAX_URLS", 2)
    with pytest.raises(ValueError):
        render_sitemap_pages(_BASE)
