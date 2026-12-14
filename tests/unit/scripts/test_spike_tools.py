"""The split spike's labeller and scorer (NEU-3037).

`scripts/spike_label.py` labels stories with a model and `scripts/spike_score.py` scores a
replay against those labels (NEU-3031 spec § *Training data*, § *Exploration*). These pin how
a labeller reply becomes a label, how the labeller is checked against the hand labels, and how
a replay's events and cost are scored. The labelling itself calls models and is run by hand.
"""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from scripts.spike_label import check, json_array, parse_labels
from scripts.spike_score import joint_cutoff, projection, story_scores, true_events
from upmovies.link.metrics import PublishedEvent


def _row(url: str, *films: tuple[str, int], outcome: str = "undecided", hand=None) -> dict:
    return {
        "url": url,
        "rule": {"outcome": outcome},
        "candidates": [
            {"n": n, "film_id": f"film-{tmdb}", "tmdb_id": tmdb, "title": title}
            for n, (title, tmdb) in enumerate(films, start=1)
        ],
        "labels": hand or {},
    }


def _hand(tmdb: int | None, *, news: bool | None = True) -> dict:
    return {
        "relation": "about" if tmdb else "none",
        "film_tmdb_id": tmdb,
        "is_production_news": news,
        "should_publish": tmdb is not None and news is not False,
    }


def test_the_first_array_in_a_reply_is_read_and_prose_around_it_ignored():
    assert json_array('Here: [{"id": "s1"}] and also [1]') == [{"id": "s1"}]
    with pytest.raises(ValueError):
        json_array("no array here")


def test_a_reply_becomes_one_label_per_answered_story():
    rows = [_row("a", ("Dune", 1), ("Dune Two", 2)), _row("b", ("Heat", 3)), _row("c")]
    raw = """[
      {"id": "s1", "relation": "about", "film": 2, "production_news": true},
      {"id": "s2", "relation": "about", "film": 1, "production_news": false,
       "category": "reaction"}
    ]"""
    a, b = parse_labels(raw, rows)
    assert a["film_tmdb_id"] == 2 and a["should_publish"]
    assert b["film_tmdb_id"] == 3 and not b["should_publish"] and b["category"] == "reaction"
    assert [lab["url"] for lab in (a, b)] == ["a", "b"]


def test_a_film_number_past_the_cap_or_off_the_list_names_no_film():
    rows = [_row("a", ("Dune", 1), ("Heat", 3))]
    raw = '[{"id": "s1", "relation": "about", "film": 2, "production_news": true}]'
    (capped,) = parse_labels(raw, rows, max_candidates=1)
    assert capped["film_id"] is None and capped["relation"] == "none"
    assert not capped["should_publish"]


def test_should_publish_counts_only_on_the_hand_labelled_film():
    rows = [
        _row("a", hand=_hand(1)),
        _row("b", hand=_hand(2)),
        _row("c", hand=_hand(None)),
        _row("d", outcome="reject", hand=_hand(4)),
    ]

    def lab(url: str, tmdb: int | None, publish: bool) -> dict:
        return {
            "url": url,
            "film_tmdb_id": tmdb,
            "should_publish": publish,
            "production_news": publish,
        }

    labels = [lab("a", 1, True), lab("b", 9, True), lab("c", None, False), lab("d", 4, True)]
    plain = check(rows, labels)
    assert (plain["tp"], plain["fp"], plain["fn"]) == (2, 1, 1)
    assert plain["fp_on_wrong_film"] == 1
    behind_the_rule = check(rows, labels, with_rule=True)
    assert (behind_the_rule["tp"], behind_the_rule["fn"]) == (1, 2)


def test_true_events_are_cut_to_the_window_and_dropped_when_empty():
    film = str(uuid4())
    events = [
        {"film_id": film, "event": "trailer", "urls": ["a", "b"]},
        {"film_id": film, "event": "casting", "urls": ["z"]},
    ]
    (event,) = true_events(events, {"a"})
    assert event.story_urls == frozenset({"a"})


def test_a_published_story_is_right_only_on_its_labelled_film():
    film, other = uuid4(), uuid4()
    when = datetime(2026, 12, 1, tzinfo=UTC)
    published = [
        PublishedEvent(key="e1", film_id=film, created_at=when, story_urls=frozenset({"a", "b"})),
        PublishedEvent(key="e2", film_id=other, created_at=when, story_urls=frozenset({"c"})),
    ]
    labels = {
        "a": {"should_publish": True, "film_id": str(film)},
        "b": {"should_publish": False, "film_id": None},
        "c": {"should_publish": True, "film_id": str(film)},
        "d": {"should_publish": True, "film_id": str(film)},
    }
    scores = story_scores(published, labels, {"a", "b", "c", "d"})
    assert scores["right"] == 1
    assert scores["precision"] == round(1 / 3, 4) and scores["recall"] == round(1 / 3, 4)


def test_the_projection_scales_production_cost_by_the_replay_s_ratio():
    baseline = {"cost_usd_uncached": {"link": 1.0, "cluster": 2.0}}
    summary = {
        "arrangement": {
            "link_provider": "anthropic",
            "cluster_provider": "anthropic",
            "gate_provider": "anthropic",
        },
        "cost_usd_uncached": {"link": 2.0, "cluster": 1.0, "gate": 0.5},
    }
    month = projection(summary, baseline)
    assert month["by_stage"] == pytest.approx(
        {"link": 4.86, "cluster": 7.935, "gate": 1.215, "summarize": 0.07}, abs=0.01
    )
    assert month["anthropic"] == pytest.approx(4.86 + 7.935 + 1.215 + 0.07, abs=0.01)
    assert month["affordable"]


def test_the_identity_cut_off_passes_on_both_curves_at_scores_neither_shares():
    # (cut-off, precision, coverage), highest first, as `decider_curve` gives them. No score
    # is on both curves: the cut-off is read off each curve at the lowest score both pass.
    fixture = [(0.99, 1.0, 0.1), (0.95, 0.99, 0.3), (0.90, 0.97, 0.5)]
    training = [(0.98, 1.0, 0.1), (0.93, 0.985, 0.2), (0.80, 0.90, 0.6)]
    assert joint_cutoff([fixture, training], 0.98) == 0.93
    assert joint_cutoff([fixture, training], 0.995) == 0.98
    assert joint_cutoff([fixture, [(0.5, 0.9, 1.0)]], 0.98) is None
