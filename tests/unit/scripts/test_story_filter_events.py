"""The NEU-3061 spike's tooling: the story-type filters judged on true events lost, with no
model call (`docs/specs/NEU-3061-story-filter-events.md`)."""

import argparse
import json
from pathlib import Path

import pytest

from scripts.spike_filter import (
    CANDIDATES,
    NEWS_CUTOFF,
    RULINGS_EVENTS_KEPT,
    TODAY_RAISED,
    Event,
    Story,
    check_events,
    choose,
    estimate,
    events_in,
    freeze,
    late_events,
    lost_events,
    measure_events,
    measure_events_filter,
    news_digest,
    pick_event_cutoff,
    replay_week,
    rulings,
    split_weeks,
)

FILTER = "replace.words.news"
AFTER = "after-link.words.news"


def _s(
    url: str,
    film: str | None,
    day: str = "2026-11-10",
    should: bool = False,
    fetched_at: str | None = None,
) -> Story:
    return Story(
        url=url,
        film_id=film,
        day=day,
        week=0,
        should=should,
        headline=url,
        fetched_at=fetched_at or f"{day}T12:00:00+00:00",
    )


def _e(key: str, *urls: str) -> Event:
    return Event(key=key, urls=frozenset(urls))


# --- The keep rule ---------------------------------------------------------------------------


def test_an_event_is_kept_by_any_one_story_and_lost_only_when_all_its_stories_are_rejected():
    events = [_e("one", "a", "b"), _e("two", "c")]
    assert lost_events(events, {"b"}) == [events[1]]
    assert lost_events(events, {"a", "c"}) == []
    assert lost_events(events, set()) == events


def test_the_cut_off_loses_exactly_the_allowed_number_of_events():
    events = [_e("e1", "a", "b"), _e("e2", "c"), _e("e3", "d")]
    scores = {"a": 0.2, "b": 0.9, "c": 0.5, "d": 0.7}
    today = dict.fromkeys(scores, 1.0)
    for allowed, expected in ((0, 0.5), (1, 0.7), (2, 0.9)):
        cut = pick_event_cutoff(scores, events, "replace", today, allowed)
        assert cut == pytest.approx(expected)
        kept = {u for u, s in scores.items() if s >= cut}
        assert len(lost_events(events, kept)) == allowed


def _picking() -> list[Story]:
    return [
        _s("a", "F1", "2026-11-10", should=True),
        _s("b", "F1", "2026-11-11", should=True),
        _s("c", "F2", "2026-11-12", should=True),
        _s("d", "F1", "2026-11-13", should=True),
        _s("n1", "F1", "2026-11-10"),
        _s("n2", "F2", "2026-11-12"),
    ]


PICKING_EVENTS = [_e("F1:one", "a", "b"), _e("F2:two", "c"), _e("F1:three", "d")]


def test_after_link_and_today_raised_count_the_events_today_s_classifier_already_loses():
    # Today's classifier rejects `d`, the one story of event three: it loses one event, so
    # each may lose one more.
    today = {"a": 0.9, "b": 0.8, "c": 0.6, "d": 0.01, "n1": 0.5, "n2": 0.4}
    after = {"a": 0.9, "b": 0.3, "c": 0.6, "d": 0.99, "n1": 0.1, "n2": 0.05}
    got = measure_events_filter(AFTER, after, _picking(), PICKING_EVENTS, set(), today)
    assert got["events_allowed"] == 2
    assert got["events_lost"] == 2
    # `d` scores highest but today's classifier rejected it ahead of the filter.
    assert got["cutoff"] == pytest.approx(0.9)
    raised = measure_events_filter(TODAY_RAISED, today, _picking(), PICKING_EVENTS, set(), today)
    assert (raised["events_allowed"], raised["events_lost"]) == (2, 2)
    assert raised["cutoff"] == pytest.approx(0.9)
    assert raised["cutoff"] >= NEWS_CUTOFF


def test_a_late_event_is_kept_and_counted_with_its_days():
    events = [_e("late", "a", "b"), _e("on-time", "c", "d"), _e("lost", "e")]
    day = {"a": "2026-11-10", "b": "2026-11-13", "c": "2026-11-10", "d": "2026-11-12"}
    day["e"] = "2026-11-10"
    keep = {"b", "c"}
    assert late_events(events, keep, day) == {"late": 3}
    assert lost_events(events, keep) == [events[2]]


def test_the_saving_on_no_news_stories_alone_puts_back_dropped_should_publish_stories():
    today = {"a": 0.9, "b": 0.8, "c": 0.6, "d": 0.01, "n1": 0.5, "n2": 0.4}
    scores = {"a": 0.9, "b": 0.3, "c": 0.6, "d": 0.7, "n1": 0.1, "n2": 0.05}
    got = measure_events_filter(FILTER, scores, _picking(), PICKING_EVENTS, set(), today)
    put_back = {"a", "b", "c"} | {u for u, s in scores.items() if s >= got["cutoff"]}
    assert got["saving_no_news_only"] == pytest.approx(
        estimate(_picking(), put_back, today)["saving"]
    )
    assert got["stories_lost"] > 0
    assert got["saving_no_news_only"] < got["saving"]


# --- The picking weeks and the replay week ---------------------------------------------------


def _jsonl(path: Path, rows: list[dict]) -> Path:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


def _measure_case(tmp_path: Path, stories: list[Story], events: list[dict], scores: dict):
    tmp_path.mkdir(parents=True, exist_ok=True)
    rows = [
        {"url": s.url, "day": s.day, "fetched_at": s.fetched_at, "title": s.headline}
        for s in stories
    ]
    labels = [{"url": s.url, "film_id": s.film_id, "should_publish": s.should} for s in stories]
    fixture = [{"url": "fx", "labels": {"should_publish": True}}]
    scores_dir = tmp_path / "scores"
    scores_dir.mkdir()
    _jsonl(scores_dir / f"{FILTER}.jsonl", [{"url": u, "score": v} for u, v in scores.items()])
    return argparse.Namespace(
        rows=_jsonl(tmp_path / "rows.jsonl", rows),
        labels=_jsonl(tmp_path / "labels.jsonl", labels),
        fixture=_jsonl(tmp_path / "fixture.jsonl", fixture),
        news_scores=_jsonl(tmp_path / "today.jsonl", [{"url": u, "score": 0.9} for u in scores]),
        scores_dir=scores_dir,
        events=_jsonl(tmp_path / "events.jsonl", events),
        fitted_costs=None,
    )


def _events_file(extra: list[str]) -> list[dict]:
    return [
        {"film_id": "F1", "event": "one", "urls": ["a", "b"]},
        {"film_id": "F2", "event": "two", "urls": ["c", *extra]},
        {"film_id": "F1", "event": "three", "urls": ["d"]},
    ]


def test_a_replay_week_story_changes_nothing_measure_writes_but_the_count_set_aside(
    tmp_path: Path,
):
    scores = {"a": 0.9, "b": 0.3, "c": 0.6, "d": 0.7, "n1": 0.1, "n2": 0.05, "fx": 0.9}
    # Its `day` is in the picking weeks, but it was fetched in the replay week.
    r = _s("r", "F2", "2026-11-29", should=True, fetched_at="2026-11-30T01:00:00+00:00")
    # Its `day` is in the replay week, but it was fetched in the picking weeks.
    p = _s("p", "F2", "2026-11-30", fetched_at="2026-11-29T23:00:00+00:00")
    without = measure_events(
        _measure_case(tmp_path / "a", [*_picking(), p], _events_file([]), scores | {"p": 0.1})
    )
    with_r = measure_events(
        _measure_case(
            tmp_path / "b",
            [*_picking(), p, r],
            _events_file(["r"]),
            scores | {"p": 0.1, "r": 0.01},
        )
    )
    assert with_r["population"].pop("replay_week_set_aside") == 1
    assert without["population"].pop("replay_week_set_aside") == 0
    assert with_r == without
    assert without["population"]["picking_stories"] == 7


def test_an_event_with_stories_on_both_sides_is_cut_to_each_part_s():
    picking = [_s("a", "F", should=True), _s("n", "F")]
    replay = [_s("b", "F", "2026-12-01", should=True)]
    event = _e("F:one", "a", "b")
    assert events_in([event], picking) == [_e("F:one", "a")]
    assert events_in([event], replay) == [_e("F:one", "b")]


def test_measure_stops_on_a_should_publish_story_in_no_event():
    with pytest.raises(SystemExit, match="in no event"):
        check_events([_s("a", "F", should=True), _s("b", "F", should=True)], [_e("F:x", "a")])
    with pytest.raises(SystemExit, match="not among the training rows"):
        check_events([_s("a", "F", should=True)], [_e("F:x", "a", "ghost")])


def _replay_case(tmp_path: Path, rejected: int) -> tuple[argparse.Namespace, bytes]:
    stories = [
        _s(f"r{i}", "F", "2026-12-0" + str(i + 1), should=True, fetched_at=None) for i in range(3)
    ]
    scores = {s.url: 0.1 if i < rejected else 0.9 for i, s in enumerate(stories)}
    args = _measure_case(
        tmp_path,
        stories,
        [{"film_id": "F", "event": f"e{i}", "urls": [f"r{i}"]} for i in range(3)],
        scores,
    )
    settings = {
        "unit": "events",
        "winner": FILTER,
        "position": "replace",
        "cutoff": 0.5,
        "extra_events": 1,
    }
    committed = json.dumps(settings).encode()
    args.settings = tmp_path / "settings.json"
    args.settings.write_bytes(committed)
    return args, committed


def test_the_replay_week_passes_at_one_event_more_than_today_s_classifier_and_fails_at_two(
    tmp_path: Path,
):
    one = replay_week(*_replay_case(tmp_path / "one", 1))
    assert (one["today"]["events_lost"], one["winner_figures"]["events_lost"]) == (0, 1)
    assert one["passes"] is True
    two = replay_week(*_replay_case(tmp_path / "two", 2))
    assert two["passes"] is False


def test_the_replay_week_refuses_settings_that_are_not_the_committed_ones(tmp_path: Path):
    args, committed = _replay_case(tmp_path, 0)
    with pytest.raises(SystemExit, match="commit it first"):
        replay_week(args, committed.replace(b"0.5", b"0.4"))


# --- The winner and the rulings --------------------------------------------------------------


def test_today_raised_can_win_and_comes_first_within_two_points():
    results = {
        TODAY_RAISED: {"saving": 0.12, "meets_keep_rule": True},
        "replace.words.news": {"saving": 0.135, "meets_keep_rule": True},
        "after-link.average.type": {"saving": 0.30, "meets_keep_rule": False},
    }
    assert choose(results, CANDIDATES) == TODAY_RAISED
    results["replace.words.news"]["saving"] = 0.145
    assert choose(results, CANDIDATES) == "replace.words.news"
    # Without NEU-3061's candidates, `today-raised` is a reference row, as in NEU-3046.
    assert choose({TODAY_RAISED: {"saving": 0.5}}) is None


def _ruled(url: str, should: bool, event: str | None) -> dict:
    return {"url": url, "ruling": {"should_publish": should, "film_id": "F", "event": event}}


def _event_rulings_case(tmp_path: Path, events_kept: int) -> tuple[argparse.Namespace, bytes]:
    # 72 events: the first has 40 stories, so the story count moves far more than the events.
    stories = [_ruled(f"big{i}", True, "e0") for i in range(40)]
    stories += [_ruled(f"s{i}", True, f"e{i}") for i in range(1, 72)]
    stories.append(_ruled("nn", False, None))
    lost = 72 - events_kept
    scores = {s["url"]: 0.9 for s in stories} | {"nn": 0.1}
    for i in range(1, lost + 1):
        scores[f"s{i}"] = 0.1
    settings = {
        "unit": "events",
        "winner": TODAY_RAISED,
        "position": "replace",
        "cutoff": 0.5,
        "rulings_kept": RULINGS_EVENTS_KEPT,
        "model_sha256": news_digest(),
    }
    committed = json.dumps(settings).encode()
    (tmp_path / "settings.json").write_bytes(committed)
    (tmp_path / "rulings.json").write_text(json.dumps({"stories": stories}))
    today = _jsonl(tmp_path / "today.jsonl", [{"url": u, "score": v} for u, v in scores.items()])
    args = argparse.Namespace(
        settings=tmp_path / "settings.json",
        model_dir=None,
        scores=today,
        news_scores=today,
        rulings=tmp_path / "rulings.json",
    )
    return args, committed


def test_the_rulings_check_on_events_passes_at_71_kept_and_fails_at_70(tmp_path: Path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    passing = rulings(*_event_rulings_case(tmp_path / "a", 71))
    assert (passing["events"], passing["events_kept"], passing["passes"]) == (72, 71, True)
    failing = rulings(*_event_rulings_case(tmp_path / "b", 70))
    assert (failing["events_kept"], failing["passes"]) == (70, False)
    # 40 of its stories kept in one event leave the story count far over any story bar.
    assert failing["kept"] == 109


def test_measure_events_stops_on_a_should_publish_story_in_no_event(tmp_path: Path):
    scores = {"a": 0.9, "b": 0.3, "c": 0.6, "d": 0.7, "n1": 0.1, "n2": 0.05, "fx": 0.9}
    events = [e for e in _events_file([]) if e["event"] != "three"]
    with pytest.raises(SystemExit, match="in no event"):
        measure_events(_measure_case(tmp_path, _picking(), events, scores))


def test_a_fetched_at_with_no_time_zone_stops_the_split():
    with pytest.raises(SystemExit, match="no time zone"):
        split_weeks([_s("a", "F", fetched_at="2026-11-29T23:00:00")])


def test_freeze_takes_today_raised_with_no_model_and_the_ticket_and_unit_from_the_report(
    tmp_path: Path,
):
    report = {
        "ticket": "NEU-3061",
        "unit": "events",
        "winner": TODAY_RAISED,
        "filters": {TODAY_RAISED: {"cutoff": 0.2, "saving": 0.11}},
    }
    (tmp_path / "measure.json").write_text(json.dumps(report))
    args = argparse.Namespace(measure=tmp_path / "measure.json", model_dir=None)
    settings = freeze(args)
    assert (settings["ticket"], settings["unit"], settings["position"]) == (
        "NEU-3061",
        "events",
        "replace",
    )
    assert settings["model_sha256"] == news_digest()
    assert (settings["rulings_kept"], settings["extra_events"]) == (RULINGS_EVENTS_KEPT, 1)
