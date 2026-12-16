"""The NEU-3046 story-type filter spike's tooling, with no model call.

`scripts/spike_label.py types` labels each story's news value and type with Haiku 5.5, and
`scripts/spike_filter.py` picks the cut-offs, estimates each filter's cluster-cost saving and
names the winner (`docs/specs/NEU-3046-story-type-classifier.md`).
"""

import argparse
import json
from pathlib import Path

import pytest

from scripts.spike_filter import (
    NEWS_CUTOFF,
    SKIP_COSTS,
    Story,
    choose,
    estimate,
    lowest_cutoff,
    model_digest,
    pick_cutoff,
    replay_scores,
    rulings,
)
from scripts.spike_label import (
    STORY_TYPES,
    append_jsonl,
    hand_type,
    parse_types,
    type_todo,
    types_check,
)
from scripts.spike_score import ship_rule


def _story(url: str, day: str = "2026-11-10") -> dict:
    return {"url": url, "day": day, "title": f"Headline {url}", "dek": "A dek."}


# --- The type labeller's file ---------------------------------------------------------------


def test_a_reply_becomes_one_line_per_story_in_the_contract_s_shape():
    rows = [_story("a"), _story("b"), _story("c")]
    raw = json.dumps(
        [
            {"id": "s1", "production_news": True, "type": "casting"},
            {"id": "s2", "production_news": False, "type": "reaction"},
            {"id": "s3", "production_news": None, "type": "not-film"},
        ]
    )
    assert parse_types(raw, rows) == [
        {"url": "a", "production_news": True, "type": "casting"},
        {"url": "b", "production_news": False, "type": "reaction"},
        {"url": "c", "production_news": None, "type": "not-film"},
    ]


def test_an_unknown_type_a_bad_news_value_or_a_left_out_story_gives_no_line():
    rows = [_story("a"), _story("b"), _story("c")]
    raw = "Here you go: " + json.dumps(
        [
            {"id": "s1", "production_news": True, "type": "explosion"},
            {"id": "s2", "production_news": "yes", "type": "casting"},
        ]
    )
    assert parse_types(raw, rows) == []


def test_a_second_run_asks_only_for_what_is_missing(tmp_path: Path):
    out = tmp_path / "types.jsonl"
    rows = [_story("a"), _story("b"), _story("c"), _story("a")]
    first = json.dumps([{"id": "s1", "production_news": False, "type": "roundup"}])
    append_jsonl(out, parse_types(first, rows[:2]))
    assert [r["url"] for r in type_todo(rows, out)] == ["b", "c"]


def test_the_type_list_is_the_cluster_call_s_event_types_and_eight_no_news_types():
    assert {"casting", "trailer", "first_look", "other"} <= set(STORY_TYPES)
    assert len(STORY_TYPES) == 20
    assert STORY_TYPES[-8:] == (
        "reaction",
        "roundup",
        "streaming-move",
        "interview-quote",
        "downstream",
        "coverage",
        "not-film",
        "other-no-news",
    )


def _hand(news: bool | None, event_type: str | None = None, category: str | None = None):
    return {
        "relation": "about",
        "is_production_news": news,
        "event_type": event_type,
        "exclusion_category": category,
    }


def test_a_hand_type_is_the_event_type_for_news_and_the_category_otherwise():
    assert hand_type(_hand(True, "trailer")) == "trailer"
    assert hand_type(_hand(False, "other", "reaction")) == "reaction"
    assert hand_type(_hand(False, "other", "other")) == "other-no-news"
    assert hand_type(_hand(None, "trailer")) is None
    assert hand_type({**_hand(True, "casting"), "relation": "none"}) is None


def test_the_check_scores_news_value_on_about_stories_with_a_hand_label_only():
    rows = [
        {"url": "a", "labels": _hand(True, "casting")},
        {"url": "b", "labels": _hand(False, "other", "reaction")},
        {"url": "c", "labels": _hand(False, "other", "roundup")},
        {"url": "d", "labels": _hand(None, "trailer")},
        {"url": "e", "labels": {"relation": "none", "is_production_news": None}},
    ]
    labels = [
        {"url": "a", "production_news": True, "type": "casting"},
        {"url": "b", "production_news": False, "type": "interview-quote"},
        {"url": "c", "production_news": None, "type": "not-film"},
        {"url": "d", "production_news": True, "type": "trailer"},
    ]
    report = types_check(rows, labels)
    assert report["stories"] == 3
    assert report["news_value"] == {"agree": 2, "disagree": 1, "agreement": 0.6667}
    assert report["type"]["agreement"] == round(1 / 3, 4)
    assert report["passes"] is False


# --- Cut-offs, the cost estimate and the winner ---------------------------------------------


def test_replace_may_lose_one_in_a_hundred_should_publish_stories():
    should = {f"s{i}" for i in range(200)}
    scores = {f"s{i}": i / 1000 for i in range(200)}
    today = dict.fromkeys(should, 1.0)
    # Two of 200 may go: the cut-off is the third-lowest score, which keeps 198.
    assert pick_cutoff(scores, should, "replace", today) == pytest.approx(0.002)
    assert pick_cutoff(scores, set(list(sorted(should))[:99]), "replace", today) == 0.0


def test_after_link_spends_only_what_today_s_classifier_has_not_lost():
    should = {f"s{i}" for i in range(200)}
    scores = {f"s{i}": i / 1000 for i in range(200)}
    today = {u: 1.0 for u in should} | {"s150": 0.0}
    # Today loses one of the two allowed; the filter may lose one more among the rest.
    assert pick_cutoff(scores, should, "after-link", today) == pytest.approx(0.001)
    today |= {"s151": 0.0}
    assert pick_cutoff(scores, should, "after-link", today) == 0.0


def test_the_cut_off_keeps_0_99_on_both_populations_the_lower_of_the_two():
    training = {f"t{i}" for i in range(100)}
    fixture = {f"f{i}" for i in range(100)}
    scores = {f"t{i}": 0.5 + i / 1000 for i in range(100)} | {f"f{i}": i / 1000 for i in range(100)}
    today = dict.fromkeys(training | fixture, 1.0)
    # Each may lose one: training's own cut-off is 0.501, the fixture's 0.001; the lower holds.
    assert lowest_cutoff(scores, training, fixture, "replace", today) == pytest.approx(0.001)
    assert lowest_cutoff(scores, fixture, training, "replace", today) == pytest.approx(0.001)


def _s(url: str, film: str | None, day: str = "2026-11-10", should: bool = False) -> Story:
    return Story(url=url, film_id=film, day=day, week=0, should=should, headline=url)


def test_a_batch_that_loses_every_story_saves_its_call_and_one_losing_some_saves_stories():
    stories = [
        _s("a1", "A", should=True),
        _s("a2", "A"),
        _s("b1", "B"),
        _s("x", None),
    ]
    today = dict.fromkeys(["a1", "a2", "b1", "x"], 1.0)
    call, should, other = SKIP_COSTS["call"], SKIP_COSTS["should"], SKIP_COSTS["other"]
    base = 2 * call + should + 2 * other
    drop_b = estimate(stories, {"a1", "a2", "x"}, today)
    assert drop_b["base_cost"] == pytest.approx(base)
    assert drop_b["cost"] == pytest.approx(base - call - other)
    assert (drop_b["calls"], drop_b["stories_removed"]) == (1, 1)
    drop_a2 = estimate(stories, {"a1", "b1"}, today)
    assert drop_a2["cost"] == pytest.approx(base - other)
    assert drop_a2["no_news_rejected"] == 1 and drop_a2["no_news_in_base"] == 2


def test_a_story_replace_lets_back_in_adds_its_cost():
    stories = [_s("a1", "A", should=True), _s("c1", "C", should=True)]
    today = {"a1": 1.0, "c1": NEWS_CUTOFF / 2}
    got = estimate(stories, {"a1", "c1"}, today)
    assert got["stories_added"] == 1
    assert got["cost"] - got["base_cost"] == pytest.approx(
        SKIP_COSTS["call"] + SKIP_COSTS["should"]
    )
    assert got["saving"] < 0


def test_the_bar_is_ten_percent_at_and_either_side():
    assert choose({"replace.words.news": {"saving": 0.10}}) == "replace.words.news"
    assert choose({"replace.words.news": {"saving": 0.0999}}) is None
    assert choose({"replace.words.news": {"saving": 0.1001}}) == "replace.words.news"


def test_within_two_points_the_simplest_filter_wins():
    results = {
        "after-link.words.news": {"saving": 0.20},
        "replace.average.type": {"saving": 0.185},
        "replace.tuned.news": {"saving": 0.179},
    }
    assert choose(results) == "replace.average.type"
    results["replace.embed.news"] = {"saving": 0.18}
    assert choose(results) == "replace.embed.news"
    assert choose({"today": {"saving": 0.5}}) is None


# --- The rulings check, the replay's score file and the ship rule ---------------------------


def _ruled(url: str, should: bool, film: str | None = "F") -> dict:
    return {"url": url, "ruling": {"should_publish": should, "film_id": film}}


def _rulings_case(tmp_path: Path, kept: int) -> tuple[argparse.Namespace, bytes]:
    model = tmp_path / "model"
    model.mkdir()
    (model / "filter.joblib").write_bytes(b"weights")
    stories = [_ruled(f"sp{i}", True) for i in range(118)] + [_ruled("nn", False)]
    scores = {f"sp{i}": 0.9 if i < kept else 0.1 for i in range(118)} | {"nn": 0.1}
    settings = {
        "winner": "replace.words.news",
        "position": "replace",
        "cutoff": 0.5,
        "rulings_kept": 115,
        "model_sha256": model_digest(model),
    }
    files = {
        "settings": json.dumps(settings).encode(),
        "rulings": json.dumps({"stories": stories}).encode(),
        "scores": "".join(json.dumps({"url": u, "score": s}) + "\n" for u, s in scores.items()),
        "today": "".join(json.dumps({"url": u, "score": 1.0}) + "\n" for u in scores),
    }
    (tmp_path / "settings.json").write_bytes(files["settings"])
    (tmp_path / "rulings.json").write_bytes(files["rulings"])
    (tmp_path / "scores.jsonl").write_text(files["scores"])
    (tmp_path / "today.jsonl").write_text(files["today"])
    args = argparse.Namespace(
        settings=tmp_path / "settings.json",
        model_dir=model,
        scores=tmp_path / "scores.jsonl",
        news_scores=tmp_path / "today.jsonl",
        rulings=tmp_path / "rulings.json",
    )
    return args, files["settings"]


def test_the_rulings_check_passes_at_115_kept_and_fails_at_114(tmp_path: Path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    args, committed = _rulings_case(tmp_path / "a", 115)
    report = rulings(args, committed)
    assert (report["kept"], report["passes"]) == (115, True)
    assert (report["no_news_passing_today"], report["no_news_rejected"]) == (1, 1)
    args, committed = _rulings_case(tmp_path / "b", 114)
    assert rulings(args, committed)["passes"] is False


def test_the_rulings_check_refuses_settings_that_are_not_the_committed_ones(tmp_path: Path):
    args, committed = _rulings_case(tmp_path, 118)
    with pytest.raises(SystemExit, match="differs from the committed"):
        rulings(args, committed.replace(b"0.5", b"0.4"))
    (args.model_dir / "filter.joblib").write_bytes(b"other weights")
    with pytest.raises(SystemExit, match="digest"):
        rulings(args, committed)


def test_the_score_file_puts_rejected_stories_under_today_s_cut_off_and_kept_over_it():
    today = {"a": 0.9, "b": 0.9, "c": 0.01, "d": 0.9}
    scores = {"a": 0.8, "b": 0.2, "c": 0.8}
    lines = {r["url"]: r["score"] for r in replay_scores(scores, today, 0.5, "after-link")}
    assert lines == {"a": 1.0, "b": 0.0, "c": 0.0, "d": 1.0}
    replace = {r["url"]: r["score"] for r in replay_scores(scores, today, 0.5, "replace")}
    assert replace["c"] > NEWS_CUTOFF and replace["b"] < NEWS_CUTOFF


@pytest.mark.parametrize(
    ("arm", "passes"),
    [
        ({"found": 45.0, "f1": 0.685, "cost": 0.9}, True),
        ({"found": 44.9, "f1": 0.685, "cost": 0.9}, False),
        ({"found": 46.0, "f1": 0.68499, "cost": 0.9}, False),
        ({"found": 46.0, "f1": 0.7, "cost": 0.90001}, False),
    ],
)
def test_the_ship_rule_at_and_either_side_of_each_limit(arm: dict, passes: bool):
    control = {"found": 46.0, "f1": 0.7, "cost": 1.0}
    assert ship_rule(control, arm)["passes"] is passes


def test_ml_s_copy_of_the_type_lists_matches_the_labeller_s_and_the_cluster_call_s():
    """`ml/` cannot import `upmovies` or the scripts, so its tuples are copies: pin them."""
    import ast

    from scripts.spike_label import NEWS_TYPES, NO_NEWS_TYPES
    from upmovies.link.cluster import _VALID_TYPES

    tree = ast.parse(Path("ml/src/spike_ml/contract.py").read_text())
    copies = {
        t.id: ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        for t in node.targets
        if isinstance(t, ast.Name) and t.id in ("NEWS_TYPES", "NO_NEWS_TYPES")
    }
    assert copies == {"NEWS_TYPES": NEWS_TYPES, "NO_NEWS_TYPES": NO_NEWS_TYPES}
    assert set(NEWS_TYPES) == _VALID_TYPES
