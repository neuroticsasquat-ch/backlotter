"""The rule-verdict measurement harness's replay (NEU-2947).

`scripts/measure_rule_verdicts.py` replays production stories through the rule and scores it
against the verdict the model gave. These pin which weeks each split reads, the catalog each
story is replayed against, the dek the rule reads and the undecided sample (project spec
`bl-rule-verdicts-project-spec.md` §4.3, §4.6). The stored-state mapping and the scoring it
shares with the shadow scorer are pinned in `tests/unit/link/test_rule_scoring.py`.
"""

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest

from scripts.measure_rule_verdicts import (
    _StoredStory,
    end_of_day,
    fixture_truth,
    measurement_weeks,
    run_starts,
    split_weeks,
    undecided_sample,
    without_films_ingested_after,
)
from upmovies.link.retrieval.index import build_index, indexed_film
from upmovies.link.rule import RuleVerdict
from upmovies.link.rule_scoring import Measured, ModelVerdict, ScoredStory, Truth
from upmovies.link.validation import ValidationItem

A, B = uuid4(), uuid4()


def _rule(outcome: str, film=None) -> RuleVerdict:
    name = {"link": "title+person", "reject": "no-title-no-person", "undecided": "none"}[outcome]
    return RuleVerdict(outcome=outcome, film_id=film, rule=name)  # type: ignore[arg-type]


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


def _replayed(rule: RuleVerdict, *, story_id=None, fetched_at=None) -> ScoredStory:
    film = indexed_film(
        film_id=A, title="Heat 2", year=2027, director="Michael Mann", cast=("Adam Driver",)
    )
    return ScoredStory(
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
