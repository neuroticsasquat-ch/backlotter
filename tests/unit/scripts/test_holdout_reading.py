"""The hold-out reading's tooling (NEU-3038, spec § *What is built*).

The reading is done once, so the rules it is scored by are pinned here before it starts
(D-3038.3): the adoption rule, the true events built from Tom's rulings, the scorer refusing
an unruled published story, the pool's draw, the review pages hiding why a story was pooled,
and the hold-out flag on the two exports. The model calls and the replays are run by hand.
"""

import gzip
import html
import importlib
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from scripts.build_holdout_review import build_events_page, build_stories_page
from scripts.spike_label import first_batches, projected_spend, read_labels
from scripts.spike_pool import build_pool, fix_window, merge_rulings
from scripts.spike_score import adoption, ruled_true_events
from scripts.spike_score import main as score_main

# The export imports the replay by its bare name, as `python scripts/x.py` resolves it, so it
# is loaded that way here, through `importlib` because the linter has no `scripts/` on its path.
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
spike_export = importlib.import_module("spike_export")

# What the pass-1 page must never name: the arrangements read on the hold-out.
SHORTLIST = (
    "today",
    "news-ranker-haiku",
    "identity>cluster-news-sonnet",
    "gate>link-haiku",
    "news-ranker-hint",
    "identity>cluster-news",
)

FILM_A, FILM_B = str(uuid4()), str(uuid4())


# --- The adoption rule (NEU-3031 spec § The adoption rule) ---------------------------------

TODAY = [(0.60, 0.70), (0.62, 0.70), (0.64, 0.70)]  # mean F1 0.62, spread 0.04, recall 0.70


def test_an_arrangement_that_beats_today_by_more_than_the_spread_qualifies():
    out = adoption(TODAY, {"x": [(0.70, 0.71), (0.72, 0.70), (0.71, 0.69)]}, {"x": 10.0})
    assert out["today"] == {"mean_f1": 0.62, "mean_recall": 0.7, "spread": 0.04}
    assert out["arrangements"]["x"]["qualifies"]
    assert out["adopt"] == "x"


def test_an_arrangement_short_of_the_spread_on_its_lowest_run_does_not_qualify():
    # Its best runs beat today easily; its lowest beats today's mean by 0.03 < 0.04.
    out = adoption(TODAY, {"x": [(0.80, 0.70), (0.65, 0.70), (0.80, 0.70)]}, {"x": 1.0})
    assert not out["arrangements"]["x"]["f1_test"]
    assert out["adopt"] is None


def test_an_arrangement_losing_more_than_three_points_of_recall_does_not_qualify():
    out = adoption(TODAY, {"x": [(0.75, 0.66), (0.76, 0.75), (0.77, 0.75)]}, {"x": 1.0})
    row = out["arrangements"]["x"]
    assert row["f1_test"] and not row["recall_test"]
    assert out["adopt"] is None
    # Exactly three points under is still within the rule.
    assert adoption(TODAY, {"y": [(0.75, 0.67)]}, {"y": 1.0})["adopt"] == "y"


def test_of_two_qualifiers_within_the_spread_the_cheaper_is_adopted():
    arms = {"dear": [(0.75, 0.70)], "cheap": [(0.72, 0.70)], "far": [(0.67, 0.70)]}
    out = adoption(TODAY, arms, {"dear": 30.0, "cheap": 12.0, "far": 1.0})
    # "far" qualifies (0.05 over) but is 0.08 under the best, outside the spread.
    assert all(out["arrangements"][n]["qualifies"] for n in arms)
    assert out["adopt"] == "cheap"


def test_none_qualifying_adopts_nothing():
    out = adoption(TODAY, {"x": [(0.62, 0.70)], "y": [(0.50, 0.90)]}, {"x": 1.0, "y": 1.0})
    assert out["adopt"] is None


def test_with_a_spread_of_zero_any_lead_qualifies_and_only_a_tie_is_close():
    flat = [(0.60, 0.70)] * 3
    out = adoption(flat, {"a": [(0.61, 0.70)], "b": [(0.62, 0.70)]}, {"a": 1.0, "b": 50.0})
    assert out["today"]["spread"] == 0
    assert out["arrangements"]["a"]["qualifies"] and out["arrangements"]["b"]["qualifies"]
    assert out["adopt"] == "b"  # 0.01 apart is outside a zero spread, so cost does not decide
    assert adoption(flat, {"c": [(0.60, 0.70)]}, {"c": 1.0})["adopt"] is None


# --- True events and the scorer (D-3038.11) ------------------------------------------------


def _story(url: str, film: str | None, *, sp: bool, event: str | None = None, rnd=False):
    return {
        "url": url,
        "random": rnd,
        "pooled_by": ["random"] if rnd else ["published"],
        "opus": {"film_id": film, "production_news": sp, "should_publish": sp},
        "ruling": {
            "film_id": film,
            "film_tmdb_id": 1 if film else None,
            "production_news": sp if film else None,
            "should_publish": sp,
            "event": event,
            "note": None,
        },
    }


def test_true_events_come_from_the_rulings_and_a_random_find_joins_them():
    stories = [
        _story("a", FILM_A, sp=True, event="trailer"),
        _story("b", FILM_A, sp=True, event="trailer", rnd=True),
        _story("c", FILM_A, sp=True, event="casting"),
        _story("d", None, sp=False),
        _story("e", FILM_B, sp=False),
    ]
    truth = {e.key: e.story_urls for e in ruled_true_events(stories)}
    assert truth == {
        f"{FILM_A}:casting": frozenset({"c"}),
        f"{FILM_A}:trailer": frozenset({"a", "b"}),
    }


def _write_run(root: Path, name: str, arrangement: str, urls: list[str]) -> None:
    run = root / name
    run.mkdir(parents=True)
    events = [
        {
            "event_id": str(uuid4()),
            "film_id": FILM_A,
            "created_at": "2026-12-08T00:00:00+00:00",
            "story_urls": urls,
        }
    ]
    (run / "events.jsonl.gz").write_bytes(
        gzip.compress("".join(json.dumps(e) + "\n" for e in events).encode())
    )
    summary = {
        "arrangement": {
            "name": arrangement,
            "link_provider": "deepinfra",
            "cluster_provider": "anthropic",
        },
        "hold_out": True,
        "window": WINDOW,
        "cost_usd": {"link": 1.0, "cluster": 2.0},
        "cost_usd_uncached": {"link": 1.0, "cluster": 2.0},
    }
    (run / "summary.json").write_text(json.dumps(summary))


def _rulings(tmp_path: Path, stories: list[dict[str, Any]]) -> Path:
    path = tmp_path / "rulings.json"
    path.write_text(
        json.dumps(
            {
                "window": {**WINDOW, "stories": 2},
                "freeze_commit": "abc",
                "spend": {"labels": 4.0, "before": 50.81, "cap": 120.0},
                "stories": stories,
            }
        )
    )
    return path


WINDOW = {"from": "2026-12-07", "to": "2026-12-12"}


def test_the_scorer_refuses_a_published_story_with_no_ruling(tmp_path, capsys):
    rulings = _rulings(tmp_path, [_story("a", FILM_A, sp=True, event="trailer")])
    _write_run(tmp_path / "runs", "today-1", "today", ["a", "unruled"])
    assert (
        score_main(["hold-out", "--rulings", str(rulings), "--runs", str(tmp_path / "runs")]) == 1
    )
    assert "no ruling" in capsys.readouterr().err


def test_the_scorer_writes_a_result_it_reproduces(tmp_path):
    rulings = _rulings(tmp_path, [_story("a", FILM_A, sp=True, event="trailer")])
    runs = tmp_path / "runs"
    for n in (1, 2, 3):
        _write_run(runs, f"today-{n}", "today", ["a"])
    out = tmp_path / "result.json"
    args = ["hold-out", "--rulings", str(rulings), "--runs", str(runs), "--out", str(out)]
    assert score_main(args) == 0
    first = out.read_text()
    result = json.loads(first)
    assert result["runs"]["today-1"]["event"]["f1"] == 1.0
    assert result["true_events"] == 1 and result["adopt"] is None
    assert result["pool"]["by_source"] == {"published": 1, "opus": 0, "random": 0}
    assert result["spend"] == {
        "runs": 9.0,
        "labels": 4.0,
        "ticket": 13.0,
        "spike": 63.81,
        "cap": 120.0,
    }
    assert score_main(args) == 0 and out.read_text() == first


def test_the_scorer_refuses_a_run_over_another_window_or_too_few_today_runs(tmp_path):
    rulings = _rulings(tmp_path, [_story("a", FILM_A, sp=True, event="trailer")])
    runs = tmp_path / "runs"
    for n in (1, 2):
        _write_run(runs, f"today-{n}", "today", ["a"])
    args = ["hold-out", "--rulings", str(rulings), "--runs", str(runs)]
    with pytest.raises(SystemExit, match="3 today runs"):
        score_main(args)
    _write_run(runs, "today-3", "today", ["a"])
    summary = runs / "today-3" / "summary.json"
    summary.write_text(summary.read_text().replace("2026-12-12", "2026-12-11"))
    with pytest.raises(SystemExit, match="not the window"):
        score_main(args)


# --- The pool (D-3038.7) and the rulings file (D-3038.10) ----------------------------------


def _row(url: str, day: int, *, candidates: bool = True) -> dict[str, Any]:
    return {
        "url": url,
        "story_id": f"id-{url}",
        "source": "Deadline",
        "title": f"<b>{url}</b>",
        "dek": "dek",
        "fetched_at": f"2026-12-{day:02d}T10:00:00+00:00",
        "candidates": [{"n": 1, "film_id": FILM_A, "tmdb_id": 1, "title": "Heat"}]
        if candidates
        else [],
    }


ROWS = [_row(f"u{i:03d}", 7 + i % 5) for i in range(300)] + [_row("bare", 8, candidates=False)]


def test_the_pool_is_the_union_plus_a_fixed_draw_from_the_rest():
    pool = build_pool(ROWS, {"u001", "u002", "outside"}, {"u002", "u003"}, sample=50)
    sources = {p["url"]: p["sources"] for p in pool}
    assert sources["u001"] == ["published"] and sources["u002"] == ["published", "opus"]
    assert sources["u003"] == ["opus"] and "outside" not in sources
    drawn = [u for u, s in sources.items() if s == ["random"]]
    assert len(drawn) == 50 and "bare" not in drawn
    # The same seed draws the same stories, whatever order the rows come in.
    again = build_pool(list(reversed(ROWS)), {"u001", "u002"}, {"u002", "u003"}, sample=50)
    assert {p["url"] for p in again if p["sources"] == ["random"]} == set(drawn)
    other = build_pool(ROWS, {"u001", "u002"}, {"u002", "u003"}, sample=50, seed=1)
    assert {p["url"] for p in other if p["sources"] == ["random"]} != set(drawn)
    # In fetch order.
    assert [p["url"] for p in pool] == sorted(
        sources, key=lambda u: next(r["fetched_at"] for r in ROWS if r["url"] == u)
    )


def test_the_window_is_cut_back_a_day_at_a_time_to_the_cap():
    window = fix_window(ROWS, date(2026, 12, 7), date(2026, 12, 12), cap=200)
    assert window["to"] == "2026-12-10"  # 60 a day: five days 300, four 240, three 180
    assert window["stories"] == 180 and window["stories_without_candidates"] == 1
    with pytest.raises(SystemExit):
        fix_window(ROWS, date(2026, 12, 7), date(2026, 12, 12), cap=10)


def test_the_rulings_file_needs_every_pooled_story_ruled_and_every_find_grouped():
    pool = [{"url": "u001", "sources": ["published"]}, {"url": "u002", "sources": ["random"]}]
    ruled = {"film_id": FILM_A, "film_tmdb_id": 1, "production_news": True, "should_publish": True}
    stories = [{"url": "u001", **ruled}, {"url": "u002", **ruled, "note": "late find"}]
    common: dict[str, Any] = dict(
        rows=ROWS, pool=pool, labels=[], window={"from": "2026-12-07"}, freeze_commit="f", seed=3038
    )
    with pytest.raises(SystemExit):
        merge_rulings(stories=stories[:1], events=[], **common)
    with pytest.raises(SystemExit):
        merge_rulings(stories=stories, events=[{"url": "u001", "event": "x"}], **common)
    merged = merge_rulings(
        stories=stories,
        events=[{"url": "u001", "event": "trailer"}, {"url": "u002", "event": "trailer"}],
        **common,
    )
    a, b = merged["stories"]
    assert not a["random"] and b["random"] and b["ruling"]["note"] == "late find"
    assert a["pooled_by"] == ["published"]
    assert b["ruling"]["event"] == "trailer"
    assert "title" not in a and "dek" not in a  # no story text is committed


# --- The review pages (D-3038.8, D-3038.9) -------------------------------------------------


def test_the_stories_page_escapes_text_hides_why_a_story_is_pooled_and_starts_locked():
    rows = [_row("u001", 7), {**_row("javascript:alert(1)", 8), "dek": "<script>x</script>"}]
    labels = [{"url": "u001", "film_id": FILM_A, "production_news": True}]
    page = build_stories_page(rows, ["u001", "javascript:alert(1)"], labels, window="w")
    assert "<b>u001</b>" not in page and "&lt;b&gt;u001&lt;/b&gt;" in page
    assert "<script>x</script>" not in page
    assert 'href="javascript:' not in page
    assert '<button class="primary" id="download" disabled>' in page
    for name in SHORTLIST:
        assert name not in page and html.escape(name) not in page, name
    assert "published" not in page.lower() and "random" not in page.lower()
    # A story Opus gave no proposal for has nothing to take: it is ruled by hand.
    assert 'data-opus-film=""' in page and f'data-opus-film="{FILM_A}"' in page
    # A page over other stories keeps its rulings apart.
    other = build_stories_page(rows, ["u001"], labels, window="w")
    key = json.loads(page.split("const CONFIG = ")[1].split(";")[0])["storeKey"]
    assert key not in other


def test_the_events_page_needs_no_ruling_for_a_film_with_one_story():
    second = str(uuid4())
    rows = [
        _row("u001", 7),
        _row("u002", 8),
        {
            **_row("u003", 9),
            "candidates": [{"n": 1, "film_id": second, "tmdb_id": 2, "title": "Dune"}],
        },
    ]
    rulings = [
        {"url": "u001", "film_id": FILM_A, "should_publish": True},
        {"url": "u002", "film_id": FILM_A, "should_publish": True},
        {"url": "u003", "film_id": second, "should_publish": True},
    ]
    events = [{"film_id": FILM_A, "event": "trailer", "urls": ["u001", "u002"]}]
    page = build_events_page(rows, rulings, events, window="w")
    assert page.count('class="confirm"') == 1
    assert f'data-film="{second}" data-tmdb="2" data-single="true"' in page
    assert 'value="trailer"' in page and 'value="only-story"' in page
    assert '<button class="primary" id="download" disabled>' in page


# --- The labeller (D-3038.6, D-3038.9) -----------------------------------------------------


def test_the_label_projection_is_made_once_the_first_200_stories_are_asked():
    batches = [[0] * 10] * 30
    assert first_batches(batches, 200) == 20
    assert first_batches(batches[:5], 200) == 0  # too few to project: no stop
    assert first_batches(batches, None) == 0
    assert projected_spend(1.0, 2.0, 200, 2000) == pytest.approx(21.0)


def test_the_pass_one_download_reads_as_labels(tmp_path):
    path = tmp_path / "stories_rulings.json"
    path.write_text(
        json.dumps({"rulings": [{"url": "u", "film_id": FILM_A, "should_publish": True}]})
    )
    assert read_labels(path)[0]["should_publish"]


# --- The exports' hold-out flag (D-3038.4) -------------------------------------------------


@pytest.mark.parametrize("what", ["window", "credits"])
def test_the_exports_refuse_the_hold_out_without_the_flag(what, tmp_path, monkeypatch, capsys):
    called = []

    async def fake(*args: Any) -> list[dict[str, Any]]:
        called.append(args)
        return []

    monkeypatch.setattr(spike_export, f"export_{what}", fake)
    argv = [what, "--from", "2026-12-07", "--to", "2026-12-09", "--out", str(tmp_path / "o")]
    assert spike_export.main(argv) == 2
    assert "hold-out guard" in capsys.readouterr().err and not called
    assert spike_export.main([*argv, "--hold-out"]) == 0
    assert len(called) == 1
