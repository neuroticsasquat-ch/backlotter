"""The rule-verdict measurement harness's arithmetic (NEU-2947).

`scripts/measure_rule_verdicts.py` replays production stories through the rule and scores it
against the verdict the model gave. These pin what the gate numbers rest on: which stored
stories carry a model verdict at all, which weeks each split reads, the figures the bars are
stated in (project spec `bl-rule-verdicts-project-spec.md` §4.3–4.4), and the shapes the review
page reads and writes.
"""

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from scripts.measure_rule_verdicts import (
    BARS,
    Excluded,
    Figures,
    Measured,
    ModelVerdict,
    Ratio,
    Replayed,
    Ruling,
    Truth,
    _StoredStory,
    end_of_day,
    export_row,
    fixture_truth,
    is_disagreement,
    measurement_weeks,
    model_verdict,
    parse_rulings,
    run_starts,
    score,
    split_weeks,
    undecided_sample,
    without_films_ingested_after,
)
from upmovies.link.retrieval.index import build_index, indexed_film
from upmovies.link.rule import RuleVerdict
from upmovies.link.validation import ValidationItem

RULINGS_FIXTURE = (
    Path(__file__).resolve().parents[2] / "fixtures" / "link" / "rule_verdict_rulings.json"
)

FILM = uuid4()


class TestModelVerdict:
    def test_a_linked_story_is_a_model_link_to_its_film(self):
        assert model_verdict("linked", FILM, None, 0.92) == ModelVerdict(
            outcome="link", film_id=FILM, note=None, confidence=0.92
        )

    @pytest.mark.parametrize(
        "note",
        ["no-match", "mention", "not-news", "not-news:interview-quote", "below-floor"],
    )
    def test_a_model_rejection_is_a_model_rejection(self, note):
        assert model_verdict("rejected", None, note, None) == ModelVerdict(
            outcome="reject", film_id=None, note=note, confidence=None
        )

    @pytest.mark.parametrize(
        ("note", "family"),
        [
            ("off-topic", "off-topic"),
            ("stale-stage:casting", "stale-stage:*"),
            ("stale-stage:trailer", "stale-stage:*"),
            ("release-date-unchanged", "release-date-unchanged"),
            ("release-date-restated", "release-date-restated"),
            ("release-date-uncorroborated", "release-date-uncorroborated"),
            ("casting-recorded", "casting-recorded"),
        ],
    )
    def test_a_cluster_stage_rejection_is_excluded(self, note, family):
        # The model linked these; the cluster stage nulled `film_id` afterwards, so the
        # stored row no longer says which film the model chose.
        assert model_verdict("rejected", None, note, None) == Excluded(
            family=family, why="cluster stage nulled the model's link"
        )

    @pytest.mark.parametrize("note", ["no-candidates", "no-decision", "out-of-list"])
    def test_a_rejection_the_model_never_made_is_excluded(self, note):
        assert model_verdict("rejected", None, note, None) == Excluded(
            family=note, why="no model verdict"
        )

    def test_an_admin_unlink_is_excluded(self):
        # Also a model link with its film erased, by a person rather than the cluster stage.
        assert model_verdict("rejected", None, "manual-unlink", None) == Excluded(
            family="manual-unlink", why="an admin unlinked the model's link"
        )

    def test_a_pending_story_is_excluded(self):
        assert model_verdict("pending", None, None, None) == Excluded(
            family="pending", why="no model verdict"
        )

    def test_an_unknown_note_is_excluded_rather_than_guessed(self):
        assert model_verdict("rejected", None, "something-new", None) == Excluded(
            family="something-new", why="unrecognized stored state"
        )

    def test_a_link_with_no_film_is_excluded_rather_than_guessed(self):
        assert model_verdict("linked", None, None, 0.9) == Excluded(
            family="linked without a film", why="unrecognized stored state"
        )


def _utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)


class TestWindow:
    # A Friday: the week it falls in is incomplete, so the window ends the Monday before.
    REFRESHED = _utc(2026, 12, 4, 10, 0)

    def test_the_window_is_the_13_complete_weeks_before_the_refresh(self):
        weeks = measurement_weeks(self.REFRESHED)
        assert len(weeks) == 13
        assert (weeks[0].start, weeks[-1].end) == (_utc(2026, 8, 31), _utc(2026, 11, 30))
        assert all(w.start.weekday() == 0 and w.end - w.start == timedelta(weeks=1) for w in weeks)
        assert [w.number for w in weeks] == list(range(1, 14))

    def test_a_refresh_at_monday_midnight_ends_the_window_there(self):
        assert measurement_weeks(_utc(2026, 11, 30))[-1].end == _utc(2026, 11, 30)

    def test_tuning_and_holdout_are_disjoint_and_cover_exactly_the_13_weeks(self):
        weeks = measurement_weeks(self.REFRESHED)
        tuning = split_weeks(weeks, "tuning")
        holdout = split_weeks(weeks, "holdout")

        assert [w.number for w in tuning] == list(range(1, 10))
        assert [w.number for w in holdout] == [10, 11, 12, 13]
        assert not set(tuning) & set(holdout)
        assert (*tuning, *holdout) == weeks
        # Contiguous: the hold-out starts the instant tuning ends.
        assert tuning[-1].end == holdout[0].start == _utc(2026, 11, 2)


A, B = uuid4(), uuid4()


def _rule(outcome: str, film=None) -> RuleVerdict:
    name = {"link": "title+person", "reject": "no-title-no-person", "undecided": "none"}[outcome]
    return RuleVerdict(outcome=outcome, film_id=film, rule=name)  # type: ignore[arg-type]


def _model(outcome: str, film=None) -> ModelVerdict:
    note = None if outcome == "link" else "no-match"
    return ModelVerdict(outcome=outcome, film_id=film, note=note, confidence=None)  # type: ignore[arg-type]


class TestScoring:
    """Eleven stories, every figure counted by hand below.

    | # | rule        | model    | ruling                      | truth               |
    |---|-------------|----------|-----------------------------|---------------------|
    | 1 | link A      | link A   | —                           | link A              |
    | 2 | link A      | link B   | link B                      | link B              |
    | 3 | link A      | reject   | reject, about A (news no)   | reject, identity A  |
    | 4 | link B      | reject   | link B (the model was wrong)| link B              |
    | 5 | reject      | reject   | —                           | reject              |
    | 6 | reject      | reject   | —                           | reject              |
    | 7 | reject      | link A   | link A                      | link A              |
    | 8 | reject      | link B   | reject (the model was wrong)| reject              |
    | 9 | undecided   | link A   | —                           | link A              |
    |10 | undecided   | reject   | —                           | reject              |
    |11 | undecided   | reject   | —                           | reject              |

    True links: 1, 2, 4, 7, 9 (5). True rejections: 3, 5, 6, 8, 10, 11 (6).
    Rule links: 1–4 (4). Rule rejections: 5–8 (4)."""

    ROWS = [
        (_rule("link", A), _model("link", A)),
        (_rule("link", A), _model("link", B)),
        (_rule("link", A), _model("reject")),
        (_rule("link", B), _model("reject")),
        (_rule("reject"), _model("reject")),
        (_rule("reject"), _model("reject")),
        (_rule("reject"), _model("link", A)),
        (_rule("reject"), _model("link", B)),
        (_rule("undecided"), _model("link", A)),
        (_rule("undecided"), _model("reject")),
        (_rule("undecided"), _model("reject")),
    ]

    def _measured(self) -> list[Measured]:
        return [Measured(story_id=uuid4(), rule=rule, model=model) for rule, model in self.ROWS]

    def _rulings(self, measured: list[Measured]) -> dict:
        def ruling(n: int, truth: str, film=None, identity=None) -> Ruling:
            return Ruling(
                story_id=measured[n - 1].story_id,
                truth=truth,  # type: ignore[arg-type]
                film_id=film,
                identity_film_id=identity,
                note=None,
            )

        rulings = [
            ruling(2, "link", B),
            ruling(3, "reject", identity=A),
            ruling(4, "link", B),
            ruling(7, "link", A),
            ruling(8, "reject"),
        ]
        return {r.story_id: r for r in rulings}

    def test_the_disagreements_are_the_rule_decided_stories_the_model_answered_otherwise(self):
        assert [n for n, (r, m) in enumerate(self.ROWS, 1) if is_disagreement(r, m)] == [
            2,
            3,
            4,
            7,
            8,
        ]

    def test_figures_against_adjudicated_truth(self):
        measured = self._measured()
        got = score(measured, self._rulings(measured))

        # Reject side. Story 7 is the one true link the rule rejected.
        assert got.link_survival == Ratio(4, 5)
        # 5, 6 and 8 of the six true rejections.
        assert got.reject_coverage == Ratio(3, 6)
        # Link side. 1, 3 and 4 name the story's film; 2 names A for a story about B.
        assert got.identity_precision == Ratio(3, 4)
        # 1 and 4 are true links to the film the rule named; 3 is about A but not news.
        assert got.full_precision == Ratio(2, 4)
        # 1 and 4 of the five true links.
        assert got.link_coverage == Ratio(2, 5)
        assert got.decided == Ratio(8, 11)

    def test_without_rulings_the_model_verdict_is_the_truth(self):
        got = score(self._measured(), {})

        # True links are now 1, 2, 7, 8, 9; the rule rejected 7 and 8.
        assert got.link_survival == Ratio(3, 5)
        assert got.reject_coverage == Ratio(2, 6)  # 5 and 6 of 3, 4, 5, 6, 10, 11
        assert got.identity_precision == Ratio(1, 4)  # an unruled rejection names no film
        assert got.full_precision == Ratio(1, 4)
        assert got.link_coverage == Ratio(1, 5)

    def test_a_ratio_with_nothing_to_divide_has_no_value(self):
        assert Ratio(0, 0).value is None
        assert Ratio(3, 4).value == 0.75


class TestRulings:
    def test_a_rulings_file_parses_into_rulings_by_story(self):
        story, other = uuid4(), uuid4()
        got = parse_rulings(
            {
                "window": "2026-11-02/2026-11-30",
                "rule_commit": "abc123",
                "rulings": [
                    {"story_id": str(story), "truth": "link", "film_id": str(A), "note": None},
                    {
                        "story_id": str(other),
                        "truth": "reject",
                        "film_id": None,
                        "identity_film_id": str(B),
                        "note": "a reaction piece",
                    },
                ],
                "undecided_sample": [{"story_id": str(story), "decidable_with_spans": True}],
            }
        )
        assert got.rulings[story] == Ruling(story, "link", A, None, None)
        assert got.rulings[other] == Ruling(other, "reject", None, B, "a reaction piece")
        assert (got.window, got.rule_commit, len(got.undecided_sample)) == (
            "2026-11-02/2026-11-30",
            "abc123",
            1,
        )

    def test_a_link_ruling_without_a_film_is_refused(self):
        with pytest.raises(ValueError, match="needs a film_id"):
            parse_rulings({"rulings": [{"story_id": str(uuid4()), "truth": "link"}]})

    def test_the_committed_hold_out_rulings_are_complete_for_the_frozen_rule(self):
        # The gate's numbers (NEU-2950, ADR-0033) are recomputed from this file, so it must
        # name the freezing commit, rule on every disagreement and answer the whole sample.
        got = parse_rulings(json.loads(RULINGS_FIXTURE.read_text(encoding="utf-8")))
        assert got.rule_commit == "2d52f4b759aa0f66bfed7cdd0a27902f2bda270f"
        assert len(got.rulings) == 23
        assert len(got.undecided_sample) == 100
        assert all(
            isinstance(row.get("decidable_with_spans"), bool) for row in got.undecided_sample
        )


def _replayed(rule: RuleVerdict, *, story_id=None, fetched_at=None) -> Replayed:
    film = indexed_film(
        film_id=A, title="Heat 2", year=2027, director="Michael Mann", cast=("Adam Driver",)
    )
    return Replayed(
        measured=Measured(
            story_id=story_id or uuid4(),
            rule=rule,
            model=ModelVerdict(outcome="reject", film_id=None, note="mention", confidence=0.8),
        ),
        headline="Michael Mann sets Heat 2 shoot",
        dek="The sequel starts in spring.",
        source="Deadline",
        url="https://example.com/heat-2",
        fetched_at=fetched_at or _utc(2026, 11, 3, 9, 0),
        candidates=(film,),
    )


class TestExports:
    def test_a_row_has_the_shape_the_review_page_reads(self):
        rule = RuleVerdict(
            outcome="link",
            film_id=A,
            rule="title+person",
            evidence={"title": "Heat 2", "person": "Michael Mann"},
        )
        row = _replayed(rule)
        assert export_row(row, {A: 1234}) == {
            "story_id": str(row.measured.story_id),
            "headline": "Michael Mann sets Heat 2 shoot",
            "dek": "The sequel starts in spring.",
            "source": "Deadline",
            "url": "https://example.com/heat-2",
            "fetched_at": "2026-11-03T09:00:00+00:00",
            "candidates": [
                {
                    "film_id": str(A),
                    "tmdb_id": 1234,
                    "title": "Heat 2",
                    "year": 2027,
                    "director": "Michael Mann",
                    "cast": ["Adam Driver"],
                }
            ],
            "rule": {
                "outcome": "link",
                "film_id": str(A),
                "rule": "title+person",
                "evidence": {"title": "Heat 2", "person": "Michael Mann"},
            },
            "model": {"outcome": "reject", "film_id": None, "note": "mention", "confidence": 0.8},
        }

    def test_the_undecided_sample_is_fixed_by_its_seed_and_skips_decided_stories(self):
        undecided = [
            _replayed(_rule("undecided"), fetched_at=_utc(2026, 11, 3) + timedelta(hours=n))
            for n in range(30)
        ]
        rows = [*undecided, _replayed(_rule("reject")), _replayed(_rule("link", A))]

        first = undecided_sample(rows, size=10)
        # The same stories in another order draw the same sample.
        again = undecided_sample(list(reversed(rows)), size=10)

        assert first == again
        assert len(first) == 10
        assert all(r.measured.rule.outcome == "undecided" for r in first)
        assert [r.fetched_at for r in first] == sorted(r.fetched_at for r in first)
        assert len(undecided_sample(rows, size=100)) == 30


def _stored(
    summary: object = "",
    *,
    has_summary: bool = True,
    linked_at: datetime | None = None,
    link_note: str = "no-match",
) -> _StoredStory:
    return _StoredStory(
        id=uuid4(),
        title="Heat 2 shoots in spring",
        summary=summary,
        has_summary=has_summary,
        source="Deadline",
        url="https://example.com/heat-2",
        fetched_at=_utc(2026, 11, 3, 22),
        film_id=None,
        link_status="rejected",
        link_note=link_note,
        link_confidence=None,
        linked_at=linked_at,
    )


class TestStoredDek:
    def test_the_dek_is_the_summary_the_model_was_shown(self):
        assert _stored("Michael Mann returns.", has_summary=True).dek == "Michael Mann returns."

    def test_a_feed_entry_with_no_summary_has_an_empty_dek(self):
        # Production reads a missing key as "", not as the text "None".
        assert _stored(None, has_summary=False).dek == ""


class TestOfferedOn:
    def test_the_catalog_is_the_one_on_the_day_the_story_was_linked(self):
        # Fetched late on the 3rd, linked by the next morning's chain: the film the story
        # reports was ingested that morning, and the model was offered it.
        assert _stored(linked_at=_utc(2026, 11, 4, 9)).offered_on == date(2026, 11, 4)

    def test_a_story_never_linked_falls_back_to_its_fetch_day(self):
        assert _stored(linked_at=None).offered_on == date(2026, 11, 3)


class TestRunStarts:
    def test_a_days_run_starts_at_its_first_verdict(self):
        stored = [
            _stored(linked_at=_utc(2026, 11, 4, 9, 7)),
            _stored(linked_at=_utc(2026, 11, 4, 9, 2)),
        ]
        assert run_starts(stored) == {date(2026, 11, 4): _utc(2026, 11, 4, 9, 2)}

    def test_an_admin_unlink_is_not_a_run(self):
        # The unlink rewrites `linked_at` at whatever hour the admin acted.
        stored = [
            _stored(linked_at=_utc(2026, 11, 4, 9, 2)),
            _stored(linked_at=_utc(2026, 11, 4, 3), link_note="manual-unlink"),
        ]
        assert run_starts(stored) == {date(2026, 11, 4): _utc(2026, 11, 4, 9, 2)}

    def test_a_story_never_linked_starts_no_run(self):
        assert run_starts([_stored(linked_at=None)]) == {}


def test_every_bar_names_a_figure():
    # A misspelled key would print the figure as "reported" and drop its gate silently.
    assert set(BARS) <= set(Figures.__dataclass_fields__)
    assert set(BARS) == {"link_survival", "reject_coverage", "full_precision", "link_coverage"}


class TestCatalogAsOf:
    def test_films_the_catalog_gained_after_the_run_started_are_dropped(self):
        # Ingested minutes after the run began: the run never offered it.
        kept, later = (
            indexed_film(film_id=A, title="Heat 2"),
            indexed_film(film_id=B, title="Ronin"),
        )
        index = build_index([kept, later])
        run = _utc(2026, 11, 3, 9, 2)
        got = without_films_ingested_after(
            index, run, {A: _utc(2026, 11, 3, 9, 1), B: _utc(2026, 11, 3, 9, 5)}
        )
        assert [f.film_id for f in got.films] == [A]

    def test_the_end_of_a_day_keeps_everything_ingested_on_it(self):
        assert end_of_day(date(2026, 11, 3)) == _utc(2026, 11, 4)


class TestFixtureTruth:
    FILMS = {1234: A}

    def _item(self, relation: str, **kwargs) -> ValidationItem:
        return ValidationItem(url="u", source="s", title="t", relation=relation, **kwargs)  # type: ignore[arg-type]

    def test_production_news_about_a_film_is_a_true_link(self):
        item = self._item("about", expected_film_tmdb_id=1234, is_production_news=True)
        assert fixture_truth(item, self.FILMS) == Truth("link", A, A)

    def test_an_unmarked_about_item_counts_as_news(self):
        # As `compute_news_value_metrics` reads it: news unless explicitly marked otherwise.
        item = self._item("about", expected_film_tmdb_id=1234)
        assert fixture_truth(item, self.FILMS) == Truth("link", A, A)

    def test_an_about_item_that_is_not_news_is_a_rejection_that_keeps_its_identity(self):
        item = self._item(
            "about",
            expected_film_tmdb_id=1234,
            is_production_news=False,
            exclusion_category="reaction",
        )
        assert fixture_truth(item, self.FILMS) == Truth("reject", None, A)

    @pytest.mark.parametrize("relation", ["mention", "none"])
    def test_a_mention_or_none_is_a_rejection_about_no_film(self, relation):
        assert fixture_truth(self._item(relation), self.FILMS) == Truth("reject", None, None)
