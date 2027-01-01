import re
from collections.abc import Mapping, Sequence
from math import ceil
from xml.sax.saxutils import escape

from upmovies.public.service import SitemapEntity, SitemapFilm

# The most URLs the sitemap protocol allows in one file (NEU-3459). It is both the size of a
# slice and the most a renderer accepts, so a mistake that overfills a file is a 500 rather than
# a file search engines drop without a word. Read it from this module when it is needed, never
# as a default argument: the tests lower it.
SITEMAP_MAX_URLS = 50_000

# The pages that are not in the catalog, all in `pages-1`. A public page that should be listed
# is one line here. The My films calendar addresses canonical to these two and stay out.
_STATIC_PATHS = ("/", "/calendar", "/calendar/at-home")

# The sections read from the catalog, in the order the index lists them.
_CATALOG_SECTIONS = ("films", "people", "studios", "franchises")

# Four digits is 500 million URLs a section, so a longer number names no file there could be,
# and refusing it here keeps its offset inside what Postgres takes.
_FILE_NAME = re.compile(r"(pages|films|people|studios|franchises)-([1-9][0-9]{0,3})")

_XMLNS = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'


def parse_sitemap_file(file: str) -> tuple[str, int] | None:
    """The section and number a child file's name stands for, or None when it names no file.
    Each file has exactly one name: `people-01` and `people` are not names."""
    match = _FILE_NAME.fullmatch(file)
    if match is None:
        return None
    section, number = match[1], int(match[2])
    if section == "pages" and number > 1:
        return None
    return section, number


def render_sitemap_index(base_url: str, counts: Mapping[str, int]) -> str:
    """The index: `pages-1`, then as many files as each catalog section's row count fills. A
    section with no rows has none. No `lastmod`: there is no true one to give for an entity
    file."""
    base = base_url.rstrip("/")
    names = ["pages-1"]
    for section in _CATALOG_SECTIONS:
        files = ceil(counts[section] / SITEMAP_MAX_URLS)
        names.extend(f"{section}-{number}" for number in range(1, files + 1))
    return _document(
        "sitemapindex",
        [f"<sitemap>{_loc(f'{base}/sitemap.xml?file={name}')}</sitemap>" for name in names],
    )


def render_sitemap_pages(base_url: str) -> str:
    base = base_url.rstrip("/")
    return _urlset([f"<url>{_loc(f'{base}{path}')}</url>" for path in _STATIC_PATHS])


def render_sitemap_films(base_url: str, films: Sequence[SitemapFilm]) -> str:
    """Films carry a `lastmod` and entities do not — see `get_sitemap_entities` for why — so the
    two have a renderer each rather than one row type with a nullable field."""
    base = base_url.rstrip("/")
    return _urlset(
        [
            f"<url>{_loc(f'{base}/film/{film.ref}')}"
            f"<lastmod>{film.lastmod.date().isoformat()}</lastmod></url>"
            for film in films
        ]
    )


def render_sitemap_entities(base_url: str, entities: Sequence[SitemapEntity]) -> str:
    base = base_url.rstrip("/")
    return _urlset(
        [f"<url>{_loc(f'{base}/{entity.path}/{entity.ref}')}</url>" for entity in entities]
    )


def _loc(url: str) -> str:
    return f"<loc>{escape(url)}</loc>"


def _urlset(entries: list[str]) -> str:
    if len(entries) > SITEMAP_MAX_URLS:
        raise ValueError(
            f"{len(entries)} URLs in one sitemap file, over the limit of {SITEMAP_MAX_URLS}"
        )
    return _document("urlset", entries)


def _document(tag: str, entries: list[str]) -> str:
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f"<{tag} {_XMLNS}>",
        *(f"  {entry}" for entry in entries),
        f"</{tag}>",
    ]
    return "\n".join(lines) + "\n"
