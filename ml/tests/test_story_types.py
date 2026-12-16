"""The NEU-3046 no-news filters: labels, folds, scores and the `types` command's output, with a
stub in place of every model."""

import json
from pathlib import Path

import numpy as np
import pytest

from spike_ml import __main__ as cli
from spike_ml.contract import NO_NEWS_TYPES, STORY_TYPES, read_types, write_jsonl
from spike_ml.story_types import (
    Story,
    average,
    balanced_weights,
    build_stories,
    classes_for,
    out_of_fold,
    score_of,
)

# --- The file contract --------------------------------------------------------------------


def test_story_type_labels_are_read_by_url_and_written_back_unchanged(tmp_path: Path):
    lines = [
        {"url": "a", "production_news": True, "type": "casting"},
        {"url": "b", "production_news": None, "type": "not-film"},
    ]
    write_jsonl(tmp_path / "t.jsonl", lines)
    assert read_types(tmp_path / "t.jsonl") == {"a": lines[0], "b": lines[1]}


def test_a_type_outside_the_list_is_refused(tmp_path: Path):
    write_jsonl(tmp_path / "t.jsonl", [{"url": "a", "production_news": True, "type": "gossip"}])
    with pytest.raises(ValueError, match="unknown story type"):
        read_types(tmp_path / "t.jsonl")


def test_the_type_list_is_twelve_event_types_and_eight_no_news_types():
    assert len(STORY_TYPES) == 20
    assert STORY_TYPES[-8:] == NO_NEWS_TYPES
    assert "not-film" in NO_NEWS_TYPES and "casting" not in NO_NEWS_TYPES


# --- Labels -------------------------------------------------------------------------------


def _row(url: str, day: str = "2026-11-10", **extra) -> dict:
    return {"url": url, "day": day, "title": f"T {url}", "dek": "d", **extra}


def _hand(news: bool | None, event_type: str = "other", category: str | None = None) -> dict:
    return {
        "relation": "about",
        "is_production_news": news,
        "event_type": event_type,
        "exclusion_category": category,
    }


def test_news_value_is_hand_then_sonnet_then_haiku_and_type_hand_then_haiku():
    fixture = [_row("f1", labels=_hand(True, "trailer")), _row("f2", labels={"relation": "none"})]
    training = [_row("t1"), _row("t2")]
    archive = [_row("a1", day="2026-07-01")]
    sonnet = {"t1": {"production_news": False}, "t2": {"production_news": None}}
    haiku = {
        "f1": {"production_news": False, "type": "reaction"},
        "f2": {"production_news": None, "type": "not-film"},
        "t1": {"production_news": True, "type": "casting"},
        "t2": {"production_news": True, "type": "trailer"},
        "a1": {"production_news": None, "type": "not-film"},
    }
    stories, counts = build_stories(fixture, training, archive, sonnet, haiku)
    by = {s.url: s for s in stories}
    assert (by["f1"].news, by["f1"].kind) == (1, "trailer")  # the hand label wins
    assert (by["f2"].news, by["f2"].kind) == (0, "not-film")  # Haiku's null is no
    assert (by["t1"].news, by["t1"].kind) == (0, "casting")  # Sonnet's news value, Haiku's type
    assert (by["t2"].news, by["t2"].kind) == (1, "trailer")  # Sonnet's null falls to Haiku
    assert by["t1"].contradictory and not by["t2"].contradictory
    assert counts["contradictory"] == {"training": 1}
    assert [by[u].fold for u in ("f1", "t1", "a1")] == ["fixture", "week-2026-46", "archive"]


def test_a_contradictory_story_trains_the_news_target_only_and_not_film_no_after_link_model():
    contra = Story("c", "t", "week-2026-46", news=0, kind="casting")
    not_film = Story("n", "t", "week-2026-46", news=0, kind="not-film")
    assert contra.trains("news", "replace") and not contra.trains("type", "replace")
    assert not_film.trains("type", "replace") and not not_film.trains("news", "after-link")


# --- Folds and scores ---------------------------------------------------------------------


def _stub_probs(n: int, classes, kind: str = "casting") -> np.ndarray:
    probs = np.zeros((n, len(classes)))
    probs[:, list(classes).index(kind if kind in classes else "yes")] = 1.0
    return probs


def test_no_fold_s_model_sees_its_own_stories_and_the_archive_trains_every_fold():
    stories = [
        Story("w1", "t", "week-2026-46", news=1, kind="casting"),
        Story("w2", "t", "week-2026-47", news=0, kind="reaction"),
        Story("fx", "t", "fixture", news=1, kind="trailer"),
        Story("ar", "t", "archive", news=0, kind="roundup"),
    ]
    seen: list[tuple[set[str], set[str]]] = []

    def fit(train, y, classes):
        trained = {s.url for s in train}

        def predict(batch):
            seen.append((trained, {s.url for s in batch}))
            return _stub_probs(len(batch), classes)

        return predict

    scored, probs = out_of_fold(stories, "news", "replace", fit)
    assert [s.url for s in scored] == ["w1", "w2", "fx"]
    assert len(seen) == 3
    for trained, predicted in seen:
        assert not trained & predicted
        assert "ar" in trained
    assert probs.shape == (3, 2)


def test_a_type_score_is_one_minus_the_no_news_types_probability():
    classes = classes_for("type")
    probs = np.zeros((1, len(classes)))
    probs[0, classes.index("casting")] = 0.5
    probs[0, classes.index("reaction")] = 0.3
    probs[0, classes.index("not-film")] = 0.2
    assert score_of(probs, "type")[0] == pytest.approx(0.5)
    news = np.array([[0.25, 0.75]])
    assert score_of(news, "news")[0] == pytest.approx(0.75)


def test_average_is_the_mean_of_the_log_odds():
    got = average([np.array([0.5]), np.array([0.9]), np.array([0.1])])
    assert got[0] == pytest.approx(0.5)
    assert average([np.array([0.8]), np.array([0.8])])[0] == pytest.approx(0.8)


def test_balanced_weights_are_n_over_k_n_c_and_zero_for_an_absent_class():
    assert balanced_weights([0, 0, 0, 1], 3) == [4 / 6, 2.0, 0.0]


# --- The command --------------------------------------------------------------------------


def test_the_types_command_writes_every_filter_and_average_and_the_report(
    tmp_path: Path, monkeypatch
):
    d = tmp_path
    write_jsonl(d / "fixture.jsonl", [_row("f1", labels=_hand(True, "casting"))])
    write_jsonl(d / "training.jsonl", [_row("t1"), _row("t2", day="2026-11-17")])
    write_jsonl(d / "archive.jsonl", [_row("a1", day="2026-07-01")])
    write_jsonl(
        d / "labels.jsonl",
        [{"url": "t1", "production_news": True}, {"url": "t2", "production_news": False}],
    )
    types = [
        {"url": u, "production_news": n, "type": k}
        for u, n, k in (
            ("f1", True, "casting"),
            ("t1", True, "trailer"),
            ("t2", False, "reaction"),
            ("a1", None, "not-film"),
        )
    ]
    write_jsonl(d / "types.jsonl", types)
    write_jsonl(d / "vectors.jsonl", [{"url": t["url"], "vector": [0.1, 0.2]} for t in types])

    def stub_fitter(model, device="cpu"):
        def fit(train, y, classes):
            return lambda batch: _stub_probs(len(batch), classes)

        return fit

    monkeypatch.setattr(cli, "fitter", stub_fitter)
    argv = ["types", "--fixture", str(d / "fixture.jsonl"), "--training"]
    argv += [str(d / "training.jsonl"), "--archive", str(d / "archive.jsonl")]
    argv += ["--labels", str(d / "labels.jsonl"), "--types", str(d / "types.jsonl")]
    argv += ["--vectors", str(d / "vectors.jsonl"), "--out-dir", str(d / "out")]
    assert cli.main(argv) == 0

    files = sorted(p.stem for p in (d / "out" / "scores").glob("*.jsonl"))
    assert len(files) == 16
    line = json.loads((d / "out/scores/after-link.average.type.jsonl").read_text().split("\n")[0])
    assert set(line) == {"url", "fold", "score", "type", "probs"}
    assert line["type"] == "casting" and line["score"] == pytest.approx(1.0, abs=1e-5)
    news = json.loads((d / "out/scores/replace.words.news.jsonl").read_text().split("\n")[0])
    assert set(news) == {"url", "fold", "score"}
    report = json.loads((d / "out" / "types.report.json").read_text())
    assert set(report["type_models"]) == {f for f in files if f.endswith(".type")}
    fixture = report["type_models"]["replace.words.type"]["fixture"]
    assert fixture["stories"] == 1 and fixture["macro_f1"] == 1.0
    assert report["labels"]["contradictory"] == {}
