"""Static feed source config for the news pipeline: the trade RSS/Atom feeds.

Seam: this lives in code for now so it ships with the app and is trivially testable. It
moves to the `news.feed` table an admin manages (ADR-0032); the fetcher only needs
`(name, url)`."""

from typing import NamedTuple


class FeedSource(NamedTuple):
    name: str  # stored as `story.source`
    url: str


FEED_SOURCES: tuple[FeedSource, ...] = (
    FeedSource("Deadline", "https://deadline.com/v/film/feed/"),
    FeedSource("Variety", "https://variety.com/v/film/feed/"),
    FeedSource("The Hollywood Reporter", "https://www.hollywoodreporter.com/c/movies/feed/"),
    FeedSource("ScreenRant", "https://screenrant.com/feed/"),
    # NEU-717 additions — each verified live to return parseable RSS with the bot UA.
    # IndieWire's `/c/news/` feed is the live one; `/c/film/` is abandoned (stale since 2024).
    FeedSource("IndieWire", "https://www.indiewire.com/c/news/feed/"),
    FeedSource("Filmmaker Magazine", "https://filmmakermagazine.com/feed/"),
    FeedSource("The Wrap", "https://www.thewrap.com/creative-content/movies/feed/"),
    # Screen Daily's broad "Latest" feed — no film-only feed exists; the linker drops
    # non-matching items downstream, so the extra breadth is harmless.
    FeedSource("Screen Daily", "https://www.screendaily.com/45187.rss"),
)
