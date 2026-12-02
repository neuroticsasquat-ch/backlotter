"""Outlet domains for stories. Person and organisation resolution key
`news.resolution_cache` on the story's domain, so both helpers here are part of that key.
Pure functions: no DB, no network."""

import tldextract

# Disable the network suffix-list fetch; rely on tldextract's bundled snapshot so this is
# deterministic and never hits the network (test rule + offline container safety).
_EXTRACT = tldextract.TLDExtract(suffix_list_urls=())


def normalize_domain(value: str | None) -> str | None:
    """Registrable domain (lowercase) for a URL, e.g. `m.mshale.com/amp` -> `mshale.com`,
    `news.bbc.co.uk` -> `bbc.co.uk`. None when there is no registrable domain."""
    if not value:
        return None
    registered = _EXTRACT(value).top_domain_under_public_suffix
    return registered.lower() or None


def domain_for_story(url: str) -> str | None:
    """The story's outlet domain: the registrable domain of its URL. None when the URL has
    none."""
    return normalize_domain(url)
