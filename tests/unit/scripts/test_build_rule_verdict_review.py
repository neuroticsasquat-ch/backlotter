"""The review page for rule-verdict disagreements (NEU-2948).

`scripts/build_rule_verdict_review.py` renders the harness's `disagreements.json` and
`undecided_sample.json` into the page the user rules on (project spec
`bl-rule-verdicts-project-spec.md` §4.5–4.6). The story text comes from feeds, so it must reach
the page escaped.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from scripts.build_rule_verdict_review import build_page, main

HEAT = "11111111-1111-1111-1111-111111111111"
HEAT_2 = "22222222-2222-2222-2222-222222222222"
GONE = "33333333-3333-3333-3333-333333333333"


def _row(
    story_id: str,
    headline: str,
    *,
    url: str = "https://example.com/story",
    rule: dict[str, Any] | None = None,
    model: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """One story in the shape `measure_rule_verdicts.export_row` writes."""
    return {
        "story_id": story_id,
        "headline": headline,
        "dek": "A dek with <i>markup</i> & an ampersand.",
        "source": "Deadline",
        "url": url,
        "fetched_at": "2026-11-03T09:00:00+00:00",
        "candidates": [
            {
                "film_id": HEAT,
                "tmdb_id": 949,
                "title": "Heat",
                "year": 1995,
                "director": "Michael Mann",
                "cast": ["Al Pacino", "Robert De Niro"],
            },
            {
                "film_id": HEAT_2,
                "tmdb_id": 1234,
                "title": "Heat 2",
                "year": 2027,
                "director": "Michael Mann",
                "cast": ["Adam Driver"],
            },
        ],
        "rule": rule
        or {
            "outcome": "link",
            "film_id": HEAT_2,
            "rule": "title+person",
            "evidence": {"title": "Heat 2", "person": "Michael Mann"},
        },
        "model": model
        or {"outcome": "reject", "film_id": None, "note": "mention", "confidence": 0.8},
    }


DISAGREEMENTS = [
    _row("aaaaaaaa-0000-0000-0000-000000000001", "<script>alert(1)</script> Heat 2 shoots"),
    _row(
        "aaaaaaaa-0000-0000-0000-000000000002",
        "Mann's next film",
        url="javascript:alert(1)",
        rule={
            "outcome": "reject",
            "film_id": None,
            "rule": "no-title-no-person",
            "evidence": {"candidates": 2},
        },
        model={"outcome": "link", "film_id": GONE, "note": None, "confidence": 0.9},
    ),
]
UNDECIDED = [_row("bbbbbbbb-0000-0000-0000-000000000001", "Heat sequel news")]


@pytest.fixture(scope="module")
def page() -> str:
    return build_page(
        DISAGREEMENTS, UNDECIDED, window="2026-09-07/2026-12-07", rule_commit="abc1234"
    )


def test_both_disagreements_and_the_undecided_section_are_on_the_page(page: str):
    for row in DISAGREEMENTS:
        assert f'data-kind="ruling" data-story-id="{row["story_id"]}"' in page
    assert "Undecided sample (1)" in page
    assert f'data-kind="undecided" data-story-id="{UNDECIDED[0]["story_id"]}"' in page


def test_story_text_is_html_escaped(page: str):
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt; Heat 2 shoots" in page
    assert "<i>markup</i>" not in page
    assert "&lt;i&gt;markup&lt;/i&gt; &amp; an ampersand." in page
    assert "Mann&#x27;s next film" in page


def test_a_url_that_is_not_http_is_never_a_link(page: str):
    assert 'href="javascript:' not in page
    assert 'href="https://example.com/story"' in page


def test_each_candidate_is_a_truth_and_so_is_a_model_film_the_replay_no_longer_offers(page: str):
    assert f'value="link:{HEAT}"> link → Heat (1995)' in page
    assert f'value="link:{HEAT_2}"> link → Heat 2 (2027)' in page
    assert f'value="link:{GONE}"> link → film {GONE} (not among the replayed candidates)' in page


def test_the_page_carries_the_window_and_commit_and_loads_nothing(page: str):
    assert '"window": "2026-09-07/2026-12-07"' in page
    assert '"ruleCommit": "abc1234"' in page
    assert "<link" not in page
    assert "src=" not in page


def test_main_builds_the_page_from_the_harness_output(tmp_path: Path, capsysbinary):
    (tmp_path / "disagreements.json").write_text(json.dumps(DISAGREEMENTS))
    (tmp_path / "undecided_sample.json").write_text(json.dumps(UNDECIDED))
    main(["--in", str(tmp_path)])
    out = capsysbinary.readouterr().out.decode("utf-8")
    assert out.startswith("<!doctype html>")
    assert "Disagreements (2)" in out
