"""Film order (NEU-3069): the one sort key the feed and the digest share."""

from upmovies.public.film_order import film_order_key, natural_title


def _order(*films: tuple[float | None, str, int]) -> list[str]:
    return [title for _pop, title, _id in sorted(films, key=lambda f: film_order_key(*f))]


def test_the_most_popular_film_comes_first():
    assert _order((1.5, "Aaa", 1), (40.0, "Zzz", 2), (3.0, "Mmm", 3)) == ["Zzz", "Mmm", "Aaa"]


def test_a_film_with_no_popularity_comes_last_and_zero_still_ranks_ahead_of_it():
    assert _order((None, "Aaa", 1), (0.0, "Zzz", 2), (0.1, "Mmm", 3)) == ["Mmm", "Zzz", "Aaa"]


def test_equal_popularity_falls_to_the_natural_title():
    """A leading "The" is skipped: "The Batman" sorts as "Batman", ahead of "Cobra"."""
    assert _order((5.0, "Cobra", 1), (5.0, "The Batman", 2)) == ["The Batman", "Cobra"]


def test_an_equal_natural_title_falls_to_the_title_casefolded_then_the_tmdb_id():
    """ "The Thing" and "Thing" tie on the natural title; casefolded, "the thing" sorts first.
    Two films titled alike tie on everything but `tmdb_id`."""
    assert _order((5.0, "The Thing", 1), (5.0, "Thing", 2)) == ["The Thing", "Thing"]
    keys = sorted([film_order_key(5.0, "Heat", 9), film_order_key(5.0, "Heat", 3)])
    assert [key[-1] for key in keys] == [3, 9]


def test_no_popularity_ties_still_break_by_title():
    assert _order((None, "Zed", 1), (None, "Abe", 2)) == ["Abe", "Zed"]


def test_natural_title_strips_a_leading_article_and_casefolds():
    assert natural_title("The Batman") == "batman"
    assert natural_title("An Affair") == "affair"
    assert natural_title("A Quiet Place") == "quiet place"
    assert natural_title("Theater") == "theater"
