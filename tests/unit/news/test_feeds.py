from upmovies.news.feeds import FEED_SOURCES


def test_the_feeds_are_the_eight_curated_trade_feeds():
    # NEU-717 expanded the set from 4 to 8; Google News is no longer fetched (ADR-0032).
    assert {s.name: s.url for s in FEED_SOURCES} == {
        "Deadline": "https://deadline.com/v/film/feed/",
        "Variety": "https://variety.com/v/film/feed/",
        "The Hollywood Reporter": "https://www.hollywoodreporter.com/c/movies/feed/",
        "ScreenRant": "https://screenrant.com/feed/",
        "IndieWire": "https://www.indiewire.com/c/news/feed/",
        "Filmmaker Magazine": "https://filmmakermagazine.com/feed/",
        "The Wrap": "https://www.thewrap.com/creative-content/movies/feed/",
        "Screen Daily": "https://www.screendaily.com/45187.rss",
    }
