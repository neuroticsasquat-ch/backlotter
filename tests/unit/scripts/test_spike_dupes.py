"""The near-duplicate pre-step spike's measure (NEU-3045, spec D-3045.4 to D-3045.6).

`scripts/spike_dupes.py` settles stories without a cluster call and scores the settling against
the model-labelled true events. These pin the settling rule, the score, the out-of-week
threshold pick and the replay bar. The measure itself is run by hand on `spike-data/`.
"""

from datetime import UTC, date, datetime, timedelta

import pytest

from scripts.spike_dupes import (
    BAR_PRECISION,
    BAR_SHARE,
    Settled,
    Story,
    candidate_pairs,
    jaccard,
    meets_bar,
    normalize_text,
    out_of_week,
    pick_threshold,
    population,
    run_case,
    settle,
    shingles,
    verdict,
)

DAY = date(2026, 11, 10)


def _story(
    url: str,
    *,
    minute: int = 0,
    day: date = DAY,
    event: str | None = "e1",
    sp: bool | None = None,
    film: str = "f1",
) -> Story:
    at = datetime(day.year, day.month, day.day, 12, tzinfo=UTC) + timedelta(minutes=minute)
    return Story(
        url=url,
        story_id=url,
        film_id=film,
        day=day,
        at=at,
        text=url,
        should_publish=sp if sp is not None else event is not None,
        event=event,
    )


def _table(scores: dict[tuple[str, str], float]):
    """A similarity read from a table of unordered URL pairs; 0 for any pair it lacks."""

    def similarity(a: Story, b: Story) -> float:
        return scores.get((a.url, b.url), scores.get((b.url, a.url), 0.0))

    return similarity


# --- The settling rule (D-3045.4) ---------------------------------------------------------


def test_the_earliest_story_is_the_representative_whatever_order_the_batch_comes_in():
    early, late = _story("early", minute=0), _story("late", minute=30)
    reps, settled = settle(
        [late, early], [], _table({("early", "late"): 0.9}), batch_at=0.5, event_at=None
    )
    assert reps == [early]
    assert [(s.story.url, s.followed.url, s.case) for s in settled] == [("late", "early", "batch")]


def test_matches_do_not_chain_through_a_settled_story():
    a, b, c = _story("a", minute=0), _story("b", minute=1), _story("c", minute=2)
    sim = _table({("a", "b"): 0.9, ("b", "c"): 0.9, ("a", "c"): 0.1})
    reps, settled = settle([a, b, c], [], sim, batch_at=0.5, event_at=None)
    assert reps == [a, c]
    assert [s.story.url for s in settled] == ["b"]


def test_a_story_under_the_threshold_is_sent():
    a, b = _story("a", minute=0), _story("b", minute=1)
    reps, settled = settle([a, b], [], _table({("a", "b"): 0.49}), batch_at=0.5, event_at=None)
    assert reps == [a, b]
    assert settled == []


def test_a_story_follows_its_best_representative():
    a, b, c = _story("a", minute=0), _story("b", minute=1), _story("c", minute=2)
    sim = _table({("a", "c"): 0.6, ("b", "c"): 0.8})
    _, settled = settle([a, b, c], [], sim, batch_at=0.5, event_at=None)
    assert [(s.story.url, s.followed.url) for s in settled] == [("c", "b")]


def test_event_is_tried_before_batch():
    old = _story("old", day=DAY - timedelta(days=2))
    a, b = _story("a", minute=0), _story("b", minute=1)
    sim = _table({("a", "b"): 0.99, ("b", "old"): 0.6})
    reps, settled = settle([a, b], [old], sim, batch_at=0.5, event_at=0.5)
    assert reps == [a]
    assert [(s.story.url, s.followed.url, s.case) for s in settled] == [("b", "old", "event")]


def test_an_event_story_over_14_days_older_is_not_matched():
    within = _story("within", day=DAY - timedelta(days=14))
    beyond = _story("beyond", day=DAY - timedelta(days=15))
    a = _story("a")
    sim = _table({("a", "beyond"): 0.99, ("a", "within"): 0.4})
    assert settle([a], [beyond], sim, batch_at=None, event_at=0.3)[1] == []
    _, settled = settle([a], [within, beyond], sim, batch_at=None, event_at=0.3)
    assert [s.followed.url for s in settled] == ["within"]


def test_event_compares_only_with_the_films_earlier_days():
    yesterday = _story("y", day=DAY - timedelta(days=1), event="e1")
    other_film = _story("o", day=DAY - timedelta(days=1), event="e9", film="f2")
    today_first = _story("t1", minute=0)
    today = _story("t2", minute=1)
    sim = _table({("t2", "t1"): 0.99, ("t2", "o"): 0.99, ("t2", "y"): 0.7})
    settled = run_case([yesterday, other_film, today_first, today], sim, "event", 0.5)
    # Not the same-day story (that is `batch`'s), not the other film's.
    assert [(s.story.url, s.followed.url) for s in settled] == [("t2", "y")]


# --- The score (D-3045.5) -----------------------------------------------------------------


def _verdict(story: Story, followed: Story, case: str = "batch") -> str:
    return verdict(Settled(story, case, followed, 1.0))  # type: ignore[arg-type]


def test_a_pair_in_the_same_true_event_is_right():
    assert _verdict(_story("a", event="e1"), _story("b", event="e1")) == "right"


def test_a_pair_in_different_true_events_is_wrong():
    assert _verdict(_story("a", event="e1"), _story("b", event="e2")) == "wrong"


@pytest.mark.parametrize("news_first", [True, False])
def test_a_mixed_pair_is_wrong_in_either_order(news_first: bool):
    news, other = _story("n", event="e1"), _story("o", event=None)
    pair = (other, news) if news_first else (news, other)
    assert _verdict(*pair) == "wrong"


def test_a_pair_where_neither_should_publish_is_unscored():
    assert _verdict(_story("a", event=None), _story("b", event=None)) == "unscored"


def test_an_event_match_by_a_story_that_should_not_publish_is_wrong():
    assert _verdict(_story("a", event=None), _story("b", event="e1"), "event") == "wrong"


# --- The population, text and pairs --------------------------------------------------------


def _row(url: str, day: str) -> dict:
    return {
        "url": url,
        "story_id": url,
        "day": day,
        "fetched_at": f"{day}T09:00:00+00:00",
        "published_at": None,
        "title": "Bond",
        "dek": "",
    }


def test_the_population_is_news_scored_stories_about_a_film():
    rows = [_row(u, "2026-11-10") for u in ("in", "low", "nofilm", "notnews")]
    labels = {
        "in": {"film_id": "f1", "should_publish": True},
        "low": {"film_id": "f1", "should_publish": True},
        "nofilm": {"film_id": None, "should_publish": False},
        "notnews": {"film_id": "f1", "should_publish": False},
    }
    news = {"in": 0.9, "low": 0.01, "nofilm": 0.9, "notnews": 0.9}
    events = [{"film_id": "f1", "event": "x", "urls": ["in"]}]
    stories = {s.url: s for s in population(rows, labels, events, news, cutoff=0.05)}
    assert set(stories) == {"in", "notnews"}
    assert stories["in"].event == "f1:x#0"
    assert stories["notnews"].event is None


def test_the_population_refuses_a_row_from_the_hold_out():
    with pytest.raises(SystemExit, match="hold-out"):
        population([_row("late", "2026-12-07")], {}, [], {})


def test_jaccard_reads_text_without_case_accents_or_punctuation():
    assert normalize_text("Pokémon:  The FILM!") == "pokemon the film"
    assert jaccard(shingles("Pokémon: The Film"), shingles("pokemon the film")) == 1.0
    assert jaccard(shingles("abcdef"), shingles("uvwxyz")) == 0.0


def test_candidate_pairs_are_one_batchs_stories_or_a_story_and_an_earlier_event_story():
    old = _story("old", day=DAY - timedelta(days=3))
    gone = _story("gone", day=DAY - timedelta(days=20))
    a, b = _story("a", minute=0), _story("b", minute=1, event=None)
    stories = [old, gone, a, b]
    assert {(x.url, y.url) for x, y in candidate_pairs(stories, "batch")} == {("a", "b")}
    assert {(x.url, y.url) for x, y in candidate_pairs(stories, "event")} == {
        ("a", "old"),
        ("b", "old"),
    }


# --- The threshold pick and the bar (D-3045.6) --------------------------------------------


def _settled(week: int, right: int, wrong: int) -> list[Settled]:
    day = date(2026, 11, 9) + timedelta(days=7 * week)
    rights = [
        Settled(_story(f"r{i}", day=day), "batch", _story("f", day=day), 1.0) for i in range(right)
    ]
    wrongs = [
        Settled(_story(f"w{i}", day=day, event="e2"), "batch", _story("f", day=day), 1.0)
        for i in range(wrong)
    ]
    return rights + wrongs


def test_the_pick_is_the_lowest_threshold_that_holds_the_precision():
    by_threshold = {0.1: _settled(0, 10, 2), 0.2: _settled(0, 19, 1), 0.3: _settled(0, 5, 0)}
    assert pick_threshold(by_threshold, {0}) == 0.2


def test_the_pick_is_none_when_no_threshold_holds_it():
    assert pick_threshold({0.1: _settled(0, 1, 1), 0.9: []}, {0}) is None


def test_the_held_out_week_never_informs_its_own_threshold():
    # Week 0 is bad at 0.1 and the other weeks are fine there: week 0's fold still picks 0.1,
    # and every other fold, which sees week 0, has to go higher.
    low = _settled(0, 1, 9) + _settled(1, 30, 0) + _settled(2, 30, 0) + _settled(3, 30, 0)
    high = _settled(0, 5, 0) + _settled(1, 5, 0) + _settled(2, 5, 0) + _settled(3, 5, 0)
    folds, pooled = out_of_week({0.1: low, 0.5: high})
    assert [f["threshold"] for f in folds] == [0.1, 0.5, 0.5, 0.5]
    assert folds[0]["wrong"] == 9
    assert (pooled.right, pooled.wrong) == (1 + 15, 9)


def test_a_fold_with_no_threshold_settles_nothing():
    folds, pooled = out_of_week({0.1: _settled(0, 0, 1) + _settled(1, 0, 1)}, weeks=[0, 1])
    assert [f["threshold"] for f in folds] == [None, None]
    assert pooled.settled == 0


@pytest.mark.parametrize(
    ("settled", "precision", "passes"),
    [
        (10, BAR_PRECISION, True),
        (10, BAR_PRECISION - 0.001, False),
        (9, BAR_PRECISION, False),
        (11, 1.0, True),
        (10, None, False),
    ],
)
def test_the_bar_at_and_either_side_of_each_limit(
    settled: int, precision: float | None, passes: bool
):
    assert BAR_SHARE == 0.10
    assert meets_bar(settled, 100, precision) is passes
