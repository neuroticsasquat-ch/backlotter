"""The file contract with the harness, and the title matcher every tagger is scored with."""

import numpy as np

from spike_ml.contract import (
    labelled_film,
    match_spans,
    normalize,
    read_jsonl,
    should_publish,
    span_matches,
    write_jsonl,
)
from spike_ml.learn import cutoff, fold_of

CANDIDATES = [
    {"n": 1, "film_id": "f1", "tmdb_id": 11, "title": "The Batman Part II", "titles": ["Batman 2"]},
    {"n": 2, "film_id": "f2", "tmdb_id": 22, "title": "Avengers: Doomsday", "titles": []},
    {"n": 3, "film_id": "f3", "tmdb_id": 33, "title": "Up", "titles": []},
]


def test_normalize_folds_case_accents_punctuation_and_a_leading_article():
    assert normalize("The Batman: Part II") == "batman part ii"
    assert normalize("Les Misérables") == "les miserables"
    assert normalize("Hello & Paris") == "hello and paris"
    assert normalize("The") == "the"


def test_a_span_names_a_title_it_equals_or_contains():
    assert span_matches("batman part ii", "batman part ii")
    assert span_matches("avengers doomsday trailer", "avengers doomsday")


def test_a_short_single_word_title_is_not_matched_inside_a_longer_span():
    assert not span_matches("up in the air", "up")
    assert span_matches("up", "up")


def test_a_span_inside_a_title_needs_two_words_and_most_of_it():
    assert span_matches("avengers doomsday", "avengers doomsday part")
    assert not span_matches("avengers", "avengers doomsday")
    assert not span_matches("the batman", "the batman part ii hidden subtitle here")


def test_match_spans_names_the_candidates_and_keeps_the_rest_unmatched():
    out = match_spans(["Batman 2", "Avengers: Doomsday", "Oppenheimer"], CANDIDATES)
    assert out == {
        "spans": ["Batman 2", "Avengers: Doomsday", "Oppenheimer"],
        "matched_film_ids": ["f1", "f2"],
        "unmatched_spans": ["Oppenheimer"],
    }


def test_the_labelled_film_is_the_hand_label_on_the_fixture_and_the_model_label_elsewhere():
    fixture = {
        "url": "u1",
        "candidates": CANDIDATES,
        "labels": {"relation": "about", "film_tmdb_id": 22, "should_publish": True},
    }
    assert labelled_film(fixture, {}) == "f2"
    assert should_publish(fixture, {})
    training = {"url": "u2", "candidates": CANDIDATES}
    labels = {"u2": {"url": "u2", "film_id": "f3", "should_publish": False}}
    assert labelled_film(training, labels) == "f3"
    assert not should_publish(training, labels)


def test_jsonl_round_trips(tmp_path):
    rows = [{"url": "u", "score": 0.5}, {"url": "v", "spans": ["Ünïcode"]}]
    assert write_jsonl(tmp_path / "x.jsonl", rows) == 2
    assert read_jsonl(tmp_path / "x.jsonl") == rows


def test_training_rows_fold_by_week_and_fixture_rows_by_url():
    assert fold_of({"url": "u", "day": "2026-11-09"}) == fold_of({"url": "v", "day": "2026-11-15"})
    assert fold_of({"url": "u", "day": "2026-11-09"}) != fold_of({"url": "u", "day": "2026-11-16"})
    assert fold_of({"url": "u", "labels": {}}).startswith("fixture-")


def test_the_cutoff_keeps_at_least_the_share_asked_for():
    scores = np.linspace(0, 1, 200)
    positive = np.ones(200, dtype=bool)
    t = cutoff(scores, positive, keep=0.99)
    assert (scores >= t).mean() >= 0.99
    assert (scores >= np.nextafter(t, 1)).mean() < 0.99
