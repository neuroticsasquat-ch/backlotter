from upmovies.news.domain import domain_for_story, normalize_domain


def test_normalize_domain_strips_subdomain_and_www():
    assert normalize_domain("https://www.mshale.com/a/b?x=1") == "mshale.com"
    assert normalize_domain("http://m.mshale.com/amp/story") == "mshale.com"


def test_normalize_domain_handles_multipart_tld():
    assert normalize_domain("https://news.bbc.co.uk/story") == "bbc.co.uk"


def test_normalize_domain_none_or_hostless():
    assert normalize_domain(None) is None
    assert normalize_domain("not a url") is None


def test_domain_for_story_prefers_resolved():
    d = domain_for_story(
        url="https://news.google.com/rss/articles/XYZ", resolved_url="https://variety.com/x"
    )
    assert d == "variety.com"


def test_domain_for_story_unresolved_google_is_none():
    # An unresolved Google redirect must NOT be tagged as google.com.
    d = domain_for_story(url="https://news.google.com/rss/articles/XYZ", resolved_url=None)
    assert d is None


def test_domain_for_story_direct_publisher():
    assert domain_for_story(url="https://deadline.com/x", resolved_url=None) == "deadline.com"
