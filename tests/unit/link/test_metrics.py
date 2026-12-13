from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from upmovies.link.metrics import (
    PublishedEvent,
    TrueEvent,
    cluster_purity,
    compute_cluster_metrics,
    compute_event_metrics,
    compute_link_metrics,
    compute_news_value_metrics,
)


def test_all_correct_links():
    m = compute_link_metrics([(1, 1), (2, 2)])
    assert (m.true_positives, m.false_positives, m.false_negatives) == (2, 0, 0)
    assert m.precision == 1.0 and m.recall == 1.0 and m.f1 == 1.0


def test_correct_rejections_are_true_negatives():
    m = compute_link_metrics([(None, None), (None, None)])
    assert m.true_negatives == 2
    assert m.precision == 0.0 and m.recall == 0.0 and m.f1 == 0.0


def test_overlink_is_false_positive():
    m = compute_link_metrics([(1, None)])
    assert m.false_positives == 1 and m.false_negatives == 0 and m.precision == 0.0


def test_missed_link_is_false_negative():
    m = compute_link_metrics([(None, 5)])
    assert m.false_negatives == 1 and m.recall == 0.0


def test_wrong_film_is_both_fp_and_fn():
    m = compute_link_metrics([(1, 2)])
    assert m.false_positives == 1 and m.false_negatives == 1


def test_cluster_purity_perfect():
    assert cluster_purity([{"a", "b"}, {"c"}], {"a": "G1", "b": "G1", "c": "G2"}) == 1.0


def test_cluster_purity_mixed():
    assert cluster_purity([{"a", "b", "c"}], {"a": "G1", "b": "G1", "c": "G2"}) == 2 / 3


def test_news_value_all_real_news_linked():
    m = compute_news_value_metrics([(True, True, None), (True, None, None)])
    assert (m.true_positives, m.false_positives, m.false_negatives) == (2, 0, 0)
    assert m.precision == 1.0 and m.recall == 1.0
    assert m.leaks_by_category == {}


def test_news_value_linked_excluded_is_a_leak():
    m = compute_news_value_metrics([(True, False, "reaction")])
    assert m.false_positives == 1 and m.precision == 0.0
    assert m.leaks_by_category == {"reaction": 1}


def test_news_value_leak_without_category_buckets_other():
    m = compute_news_value_metrics([(True, False, None)])
    assert m.leaks_by_category == {"other": 1}


def test_news_value_dropped_excluded_is_true_negative():
    m = compute_news_value_metrics([(False, False, "roundup")])
    assert m.true_negatives == 1 and not m.leaks_by_category


def test_news_value_dropped_real_news_is_false_negative():
    m = compute_news_value_metrics([(False, True, None)])
    assert m.false_negatives == 1 and m.recall == 0.0


def test_cluster_metrics_perfect():
    pred = [{"a", "b"}, {"c"}]
    gold = {"a": "g1", "b": "g1", "c": "g2"}
    m = compute_cluster_metrics(pred, gold)
    assert m.purity == 1.0
    assert m.pairwise_precision == 1.0
    assert m.pairwise_recall == 1.0
    assert m.pairwise_f1 == 1.0
    assert m.n_items == 3


def test_cluster_metrics_over_merge_drops_precision():
    pred = [{"a", "b"}]  # model merged two distinct beats
    gold = {"a": "g1", "b": "g2"}
    m = compute_cluster_metrics(pred, gold)
    assert m.pairwise_precision == 0.0  # 1 predicted pair, 0 gold pairs
    assert m.pairwise_recall == 1.0  # no gold pair to miss
    assert m.purity == 0.5
    assert m.n_predicted_pairs == 1 and m.n_gold_pairs == 0


def test_cluster_metrics_over_split_drops_recall():
    pred = [{"a"}, {"b"}]  # model fragmented one beat → duplicate events
    gold = {"a": "g1", "b": "g1"}
    m = compute_cluster_metrics(pred, gold)
    assert m.pairwise_recall == 0.0  # missed the one gold pair
    assert m.pairwise_precision == 1.0  # no predicted pair → none false
    assert m.purity == 1.0  # purity is blind to splitting
    assert m.n_predicted_pairs == 0 and m.n_gold_pairs == 1


# --- The event score (NEU-3036) ------------------------------------------------------------

FILM_A, FILM_B = uuid4(), uuid4()
T0 = datetime(2026, 11, 30, tzinfo=UTC)


def _pub(key: str, urls: str, *, film=FILM_A, minute: int = 0) -> PublishedEvent:
    return PublishedEvent(key, film, T0 + timedelta(minutes=minute), frozenset(urls.split()))


def _true(key: str, urls: str, *, film=FILM_A) -> TrueEvent:
    return TrueEvent(key, film, frozenset(urls.split()))


def test_event_score_right_event():
    m = compute_event_metrics([_pub("p1", "a b c")], [_true("t1", "a b")])
    assert m is not None
    assert m.matches == {"p1": "t1"}  # two of three stories are t1's: a majority
    assert (m.precision, m.recall, m.f1) == (1.0, 1.0, 1.0)


def test_event_score_non_news_event_is_wrong():
    # p2 holds stories that should not publish: in no true event at all.
    m = compute_event_metrics([_pub("p1", "a"), _pub("p2", "x y")], [_true("t1", "a")])
    assert m is not None
    assert m.matches == {"p1": "t1"}
    assert m.precision == 0.5 and m.recall == 1.0


def test_event_score_wrong_film_event_is_wrong():
    m = compute_event_metrics([_pub("p1", "a b", film=FILM_B)], [_true("t1", "a b")])
    assert m is not None
    assert m.matches == {}
    assert (m.precision, m.recall, m.f1) == (0.0, 0.0, 0.0)


def test_event_score_duplicate_of_a_true_event_is_wrong():
    # Two published events for one true event: the one holding more of it is right.
    m = compute_event_metrics(
        [_pub("p1", "a", minute=0), _pub("p2", "b c", minute=1)], [_true("t1", "a b c")]
    )
    assert m is not None
    assert m.matches == {"p2": "t1"}
    assert m.precision == 0.5 and m.recall == 1.0


def test_event_score_duplicate_tie_goes_to_the_earliest_created():
    m = compute_event_metrics(
        [_pub("late", "c d", minute=5), _pub("early", "a b", minute=1)], [_true("t1", "a b c d")]
    )
    assert m is not None
    assert m.matches == {"early": "t1"}
    assert m.n_right == 1 and m.n_published == 2


def test_event_score_merge_without_a_majority_is_wrong():
    # One published event merges two true events half and half: right for neither.
    m = compute_event_metrics([_pub("p1", "a b c d")], [_true("t1", "a b"), _true("t2", "c d")])
    assert m is not None
    assert m.matches == {}
    assert m.precision == 0.0 and m.recall == 0.0


def test_event_score_true_event_nobody_published_is_missed():
    m = compute_event_metrics([_pub("p1", "a")], [_true("t1", "a"), _true("t2", "z")])
    assert m is not None
    assert m.n_found == 1 and m.n_true == 2
    assert m.precision == 1.0 and m.recall == 0.5
    assert m.f1 == pytest.approx(2 / 3)


def test_event_score_no_published_events_scores_zero():
    m = compute_event_metrics([], [_true("t1", "a")])
    assert m is not None
    assert (m.precision, m.recall, m.f1) == (0.0, 0.0, 0.0)


def test_event_score_no_true_events_is_not_judged():
    assert compute_event_metrics([_pub("p1", "a")], []) is None


def test_event_score_refuses_a_story_in_two_true_events():
    with pytest.raises(ValueError, match="shares stories"):
        compute_event_metrics([], [_true("t1", "a b"), _true("t2", "b")])
