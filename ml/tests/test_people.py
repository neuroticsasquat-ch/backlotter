"""TMDB credits as ranker features and as a candidate source (NEU-3039, D-3039.6, D-3039.7)."""

import pytest

from spike_ml.people import (
    PEOPLE_FEATURES,
    CreditBook,
    company_variants,
    credit_features,
    fuzzy_named,
    people_source,
    placeholder_subject,
    unique_surnames,
)


def _row(film_id, cast, crew=(), *, days=("2026-11-30",), title="Film", collection=None):
    return {
        "film_id": film_id,
        "tmdb_id": sum(map(ord, film_id)),
        "title": title,
        "titles": [title.lower()],
        "cast": [{"name": n, "character": c, "order": i} for i, (n, c) in enumerate(cast)],
        "crew": [{"name": n, "job": j} for n, j in crew],
        "companies": ["Warner Bros. Pictures"],
        "collection": collection,
        "days": list(days),
    }


@pytest.fixture(scope="module")
def book():
    return CreditBook(
        [
            _row(
                "a",
                [("Margot Robbie", "Barbie"), ("Ryan Gosling", "Ken")],
                [("Greta Gerwig", "Director")],
            ),
            _row(
                "a", [("Ryan Gosling", "Ken")], [("Greta Gerwig", "Director")], days=("2026-11-29",)
            ),
            _row("b", [("Tom Cruise", "Ethan Hunt")], [("Christopher McQuarrie", "Director")]),
        ]
    )


def test_a_film_is_read_as_its_credits_stood_on_that_day(book):
    assert [p.name for p in book.state("a", "2026-11-30").people][:2] == [
        "margot robbie",
        "ryan gosling",
    ]
    assert "margot robbie" not in {p.name for p in book.state("a", "2026-11-29").people}
    assert {s.film_id for s in book.catalog("2026-11-30")} == {"a", "b"}
    assert book.state("b", "2026-11-29") is None


def test_only_a_surname_one_person_holds_may_be_counted_alone(book):
    surnames = unique_surnames(book.catalog("2026-11-30"))
    assert {"robbie", "gosling", "gerwig", "cruise", "mcquarrie"} <= surnames
    assert "ryan" not in surnames


def test_a_name_is_matched_fuzzily_only_from_the_same_first_letter():
    assert fuzzy_named(["jon", "hamm", "joins"], ["john", "hamm"])
    assert not fuzzy_named(["don", "hamm"], ["john", "hamm"])


def test_the_features_read_the_named_people_by_kind(book):
    state = book.state("a", "2026-11-30")
    text = "greta gerwig casts robbie in warner bros sequel"
    surnames = unique_surnames(book.catalog("2026-11-30"))
    features = dict(
        zip(PEOPLE_FEATURES, credit_features(text, text.split(), state, surnames, []), strict=True)
    )
    assert features["named_director"] == 1.0
    assert features["surname_only"] == 1.0
    assert features["people_named"] == 2.0
    assert features["company_named"] == 1.0


def test_a_placeholder_title_names_its_subject():
    assert placeholder_subject(["untitled james bond film"]) == "james bond"
    assert placeholder_subject(["dune"]) == ""
    assert company_variants("Warner Bros. Pictures") == ["warner bros", "warner bros pictures"]


def test_the_people_source_offers_a_film_by_whom_the_story_names(book):
    rows = [
        {
            "url": "u",
            "day": "2026-11-30",
            "title": "Tom Cruise signs on",
            "dek": "",
            "candidates": [],
        }
    ]
    (out,) = people_source(rows, book, min_score=1.0, top=2)
    assert out["film_ids"] == ["b"]
    assert out["added"] == ["b"]
