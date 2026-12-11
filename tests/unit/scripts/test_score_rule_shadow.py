"""The shadow scorer: stored rule verdicts against stored model verdicts (NEU-2954).

`scripts/score_rule_shadow.py` reads what the link pipeline stored in shadow and scores it
with the M1 harness's own figures (rule-verdicts spec §4.4, §4.9). These pin that a stored
`link_rule` reads back as the verdict `decide` returned, which stories are scored and which
are counted out, the figures over a hand-built set, and the consecutive-run count the
cutover rests on.
"""

from collections import Counter
from datetime import UTC, date, datetime
from typing import Any
from uuid import uuid4

from scripts.score_rule_shadow import (
    StoredStory,
    Streak,
    Window,
    format_report,
    longest_streak,
    measure,
    scored_story,
    stored_rule_verdict,
)
from upmovies.link.retrieval.index import indexed_film
from upmovies.link.rule import RuleVerdict, as_record
from upmovies.link.rule_scoring import (
    CLUSTER_STAGE,
    NO_MODEL_VERDICT,
    Ratio,
    Ruling,
    export_row,
    is_disagreement,
    score,
)

A, B = uuid4(), uuid4()

LINK_A = {
    "outcome": "link",
    "film_id": str(A),
    "rule": "quoted-title+person",
    "evidence": {"title": "Heat 2", "person": "Michael Mann"},
}
REJECT = {"outcome": "reject", "film_id": None, "rule": "no-credible-mention", "evidence": {}}
UNDECIDED = {"outcome": "undecided", "film_id": None, "rule": "none", "evidence": {}}
NO_CANDIDATES = {"outcome": "reject", "rule": "no-candidates"}


def _story(link_rule: dict[str, Any], status: str, note: str | None = None, film=None):
    return StoredStory(
        id=uuid4(),
        title="Michael Mann sets ‘Heat 2’ shoot",
        summary="The sequel starts in spring.",
        has_summary=True,
        source="Deadline",
        url="https://example.com/heat-2",
        fetched_at=datetime(2026, 12, 14, 8, tzinfo=UTC),
        film_id=film,
        link_status=status,
        link_note=note,
        link_confidence=0.9 if status == "linked" else None,
        link_rule=link_rule,
    )


class TestStoredRuleVerdict:
    def test_a_stored_verdict_reads_back_as_decide_returned_it(self):
        verdict = RuleVerdict(
            outcome="link", film_id=A, rule="quoted-title+person", evidence={"title": "Heat 2"}
        )
        assert stored_rule_verdict(as_record(verdict)) == verdict

    def test_a_zero_candidate_record_has_no_film_and_no_evidence(self):
        assert stored_rule_verdict(NO_CANDIDATES) == RuleVerdict(
            outcome="reject", film_id=None, rule="no-candidates", evidence={}
        )

    def test_an_audit_answer_is_not_read_as_the_rules(self):
        record = {**REJECT, "audit": {"outcome": "link", "film_id": str(B)}}
        assert stored_rule_verdict(record).film_id is None


class TestScoringStoredVerdicts:
    """Ten stories, every figure counted by hand below.

    | # | stored rule  | stored model                 | scored? | ruling             |
    |---|--------------|------------------------------|---------|--------------------|
    | 1 | link A       | linked A                     | yes     | —                  |
    | 2 | link A       | rejected `not-news:reaction` | yes     | reject, about A    |
    | 3 | reject       | rejected `no-match`          | yes     | —                  |
    | 4 | reject       | rejected `mention`           | yes     | —                  |
    | 5 | reject       | linked B                     | yes     | reject (model wrong)|
    | 6 | reject       | rejected `no-decision`       | excluded: no model verdict    |
    | 7 | undecided    | linked A                     | yes     | —                  |
    | 8 | undecided    | rejected `below-floor`       | yes     | —                  |
    | 9 | no-candidates| rejected `no-candidates`     | excluded: no model verdict    |
    |10 | link A       | rejected `casting-recorded`  | excluded: cluster stage       |

    Scored: 1–5, 7, 8 (7). Rule decided: 1–5 (5). Disagreements: 2 and 5."""

    STORIES = [
        _story(LINK_A, "linked", film=A),
        _story(LINK_A, "rejected", "not-news:reaction"),
        _story(REJECT, "rejected", "no-match"),
        _story(REJECT, "rejected", "mention"),
        _story(REJECT, "linked", film=B),
        _story(REJECT, "rejected", "no-decision"),
        _story(UNDECIDED, "linked", film=A),
        _story(UNDECIDED, "rejected", "below-floor"),
        _story(NO_CANDIDATES, "rejected", "no-candidates"),
        _story(LINK_A, "rejected", "casting-recorded"),
    ]

    def _rulings(self) -> dict:
        two, five = self.STORIES[1].id, self.STORIES[4].id
        return {
            two: Ruling(two, "reject", None, A, "a reaction piece"),
            five: Ruling(five, "reject", None, None, None),
        }

    def test_stories_without_a_model_verdict_are_counted_and_not_scored(self):
        pairs, excluded = measure(self.STORIES)

        assert [s.id for s, _ in pairs] == [self.STORIES[n - 1].id for n in (1, 2, 3, 4, 5, 7, 8)]
        assert excluded == Counter(
            {
                (NO_MODEL_VERDICT, "no-decision"): 1,
                (NO_MODEL_VERDICT, "no-candidates"): 1,
                (CLUSTER_STAGE, "casting-recorded"): 1,
            }
        )

    def test_the_disagreements_are_2_and_5(self):
        pairs, _ = measure(self.STORIES)
        got = [s.id for s, m in pairs if is_disagreement(m.rule, m.model)]
        assert got == [self.STORIES[1].id, self.STORIES[4].id]

    def test_figures_with_the_model_verdict_as_truth(self):
        pairs, _ = measure(self.STORIES)
        got = score([m for _, m in pairs], {})

        # True links 1, 5, 7; the rule rejected 5.
        assert got.link_survival == Ratio(2, 3)
        # True rejections 2, 3, 4, 8; the rule rejected 3 and 4.
        assert got.reject_coverage == Ratio(2, 4)
        # Rule links 1 and 2; only 1 names the story's film, an unruled rejection names none.
        assert got.identity_precision == Ratio(1, 2)
        assert got.full_precision == Ratio(1, 2)
        assert got.link_coverage == Ratio(1, 3)
        assert got.decided == Ratio(5, 7)

    def test_figures_against_adjudicated_truth(self):
        pairs, _ = measure(self.STORIES)
        got = score([m for _, m in pairs], self._rulings())

        # 5 is a true rejection now: true links are 1 and 7, and the rule rejected neither.
        assert got.link_survival == Ratio(2, 2)
        # True rejections 2, 3, 4, 5, 8; the rule rejected 3, 4 and 5.
        assert got.reject_coverage == Ratio(3, 5)
        # 2 is about A though not news: right on identity, wrong on the full verdict.
        assert got.identity_precision == Ratio(2, 2)
        assert got.full_precision == Ratio(1, 2)
        assert got.link_coverage == Ratio(1, 2)
        assert got.decided == Ratio(5, 7)

    def test_a_disagreement_offers_the_films_either_verdict_names(self):
        films = {
            A: indexed_film(film_id=A, title="Heat 2", year=2027, director="Michael Mann"),
            B: indexed_film(film_id=B, title="Ronin", year=1998),
        }
        pairs, _ = measure(self.STORIES)
        story, measured = pairs[4]  # rule rejected, model linked B

        row = export_row(scored_story(story, measured, films), {B: 8195})

        assert [c["film_id"] for c in row["candidates"]] == [str(B)]
        assert row["candidates"][0]["tmdb_id"] == 8195
        assert row["rule"] == {
            "outcome": "reject",
            "film_id": None,
            "rule": "no-credible-mention",
            "evidence": {},
        }
        assert row["model"] == {
            "outcome": "link",
            "film_id": str(B),
            "note": None,
            "confidence": 0.9,
        }
        assert row["dek"] == "The sequel starts in spring."


class TestStreak:
    def test_the_longest_run_of_consecutive_days_wins(self):
        days = [date(2026, 12, d) for d in (1, 2, 3, 5, 6, 2)]
        assert longest_streak(days) == Streak(3, date(2026, 12, 1), date(2026, 12, 3))

    def test_no_runs_is_no_streak(self):
        assert longest_streak([]) == Streak(0, None, None)


def test_the_report_states_the_streak_and_gates_only_the_reject_side():
    pairs, excluded = measure(TestScoringStoredVerdicts.STORIES)
    report = format_report(
        window=Window(date(2026, 12, 14), date(2026, 12, 27)),
        measured=[m for _, m in pairs],
        excluded=excluded,
        without_rule=4,
        streak=Streak(3, date(2026, 12, 14), date(2026, 12, 16)),
        shadow_days=5,
        rulings=None,
    )

    assert "**3 consecutive daily link runs** in shadow, 2026-12-14 to 2026-12-16" in report
    assert "not enough for the cutover, which needs 14" in report
    assert "5 of the window's 14 days" in report
    assert "| reject | link survival | 0.667 (2/3) | ≥ 0.99 ✗ |" in report
    # ADR-0033 closed the link side: its figures are reported, never gated.
    assert "| link | full precision | 0.500 (1/2) | reported |" in report
    assert "**7 stories scored**, 3 excluded. 4 stories" in report
    # The streak is three of the window's fourteen days, and the figures cover all fourteen.
    assert "rerun with `--since 2026-12-14 --until 2026-12-16`" in report


def test_a_streak_spanning_the_window_needs_no_rerun():
    window = Window(date(2026, 12, 14), date(2026, 12, 27))
    report = format_report(
        window=window,
        measured=[],
        excluded=Counter(),
        without_rule=0,
        streak=Streak(14, window.since, window.until),
        shadow_days=14,
        rulings=None,
    )
    assert "**14 consecutive daily link runs** in shadow" in report
    assert "enough for the cutover" in report
    assert "does not span the window" not in report
