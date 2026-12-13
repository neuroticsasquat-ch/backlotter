"""The arrangement replay's pure parts (NEU-3036).

`scripts/replay_arrangement.py` replays a window of production stories through an arrangement
on a scratch database (NEU-3031 spec § *The replay*). These pin the hold-out guard, that the
`today` arrangement is production's values, which days replay with the reject side on, and the
sanity check against production's stored verdicts. The replay itself calls models and is run by
hand.
"""

import re
from datetime import UTC, date, datetime
from functools import cache
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from scripts.replay_arrangement import (
    TODAY,
    HoldOutRefused,
    StoredVerdict,
    check_window,
    compare_verdicts,
    parse_args,
    replay_days,
    rule_reject_days,
    run_starts,
    window_days,
)
from upmovies.config import Settings
from upmovies.link.rule_scoring import ADMIN_UNLINK_NOTE

_PROD_COMPOSE = Path(__file__).parents[3] / "docker-compose.prod.yml"


# --- The hold-out guard ------------------------------------------------------------------


def test_a_training_window_is_allowed():
    check_window(date(2026, 11, 30), date(2026, 12, 1), hold_out=False)


def test_a_window_ending_at_the_hold_out_is_allowed():
    check_window(date(2026, 11, 9), date(2026, 12, 7), hold_out=False)


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (date(2026, 12, 7), date(2026, 12, 8)),
        (date(2026, 12, 6), date(2026, 12, 8)),  # starts before it, reaches into it
        (date(2026, 12, 20), date(2026, 12, 21)),
    ],
)
def test_a_window_reaching_the_hold_out_is_refused(start, end):
    with pytest.raises(HoldOutRefused, match="hold-out guard"):
        check_window(start, end, hold_out=False)


def test_a_hold_out_from_is_refused_as_such_whatever_to_says():
    # The DoD's literal command: `--from 2026-12-07` with the training day's `--to` left on.
    with pytest.raises(HoldOutRefused, match="hold-out guard"):
        check_window(date(2026, 12, 7), date(2026, 12, 1), hold_out=False)


def test_hold_out_flag_allows_the_hold_out():
    check_window(date(2026, 12, 7), date(2026, 12, 8), hold_out=True)


def test_an_empty_window_is_refused_even_with_the_flag():
    with pytest.raises(ValueError, match="empty window"):
        check_window(date(2026, 12, 1), date(2026, 12, 1), hold_out=True)


def test_to_defaults_to_one_day():
    args = parse_args(["--arrangement", "today", "--from", "2026-12-07"])
    assert args.end == date(2026, 12, 8)
    assert window_days(args.start, args.end) == [date(2026, 12, 7)]
    assert args.out == Path("replays/today_2026-12-07_2026-12-08")


# --- `today` is production's values ------------------------------------------------------


@cache
def _prod_compose() -> str:
    return _PROD_COMPOSE.read_text()


def _prod_fallback(name: str) -> str | None:
    """The compose seed `docker-compose.prod.yml` passes for `name`, or None if it passes none."""
    found = set(re.findall(rf'^ +{name}: "\$\{{{name}:-([^}}]*)\}}"', _prod_compose(), re.M))
    assert len(found) <= 1, f"{name} has two fallbacks: {found}"
    return found.pop() if found else None


def _production(name: str) -> str:
    """What production runs `name` at: its compose seed, else the code default."""
    fallback = _prod_fallback(name)
    if fallback is not None:
        return fallback
    by_alias = {f.alias: f for f in Settings.model_fields.values()}
    return str(by_alias[name].default)


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("LINK_PROVIDER", TODAY.link_provider),
        ("LINK_MODEL", TODAY.link_model),
        ("CLUSTER_PROVIDER", TODAY.cluster_provider),
        ("CLUSTER_MODEL", TODAY.cluster_model),
        ("LINK_BATCH_SIZE", TODAY.batch_size),
        ("LINK_CONFIDENCE_FLOOR", TODAY.floor),
        ("LINK_RETRIEVAL_THRESHOLD", TODAY.threshold),
        ("LINK_RETRIEVAL_MAX_CANDIDATES", TODAY.limit),
        ("LINK_CLUSTER_ATTACH_LIMIT", TODAY.attach_limit),
        ("LINK_CLUSTER_MAX_TOKENS", TODAY.cluster_max_tokens),
        ("LINK_SINGULAR_DEDUP_DAYS", TODAY.dedup_days),
        ("LINK_RELEASE_CHANGE_WINDOW_DAYS", TODAY.release_change_window_days),
        ("SWEEP_STORY_CONFIRM_DAYS", TODAY.story_confirm_days),
        ("LINK_RECENCY_DAYS", TODAY.recency_days),
    ],
)
def test_today_is_productions_value(setting, value):
    assert str(value) == _production(setting)


# --- What production stored ----------------------------------------------------------------

FILM_A, FILM_B = uuid4(), uuid4()


def _stored(
    status: str,
    film: UUID | None = None,
    note: str | None = None,
    *,
    linked_at: datetime | None = None,
    fetched_at: datetime = datetime(2026, 11, 30, 8, tzinfo=UTC),
) -> StoredVerdict:
    return StoredVerdict(
        story_id=uuid4(),
        url=f"https://example.com/{uuid4()}",
        fetched_at=fetched_at,
        published_at=None,
        link_status=status,
        film_id=film,
        link_note=note,
        link_confidence=0.9 if film else None,
        linked_at=linked_at,
    )


def test_run_starts_take_the_earliest_link_of_each_day_and_skip_admin_unlinks():
    early = datetime(2026, 11, 30, 9, 2, tzinfo=UTC)
    rows = [
        _stored("linked", FILM_A, linked_at=datetime(2026, 11, 30, 9, 40, tzinfo=UTC)),
        _stored("rejected", note="no-match", linked_at=early),
        _stored(
            "rejected", note=ADMIN_UNLINK_NOTE, linked_at=datetime(2026, 11, 30, 3, tzinfo=UTC)
        ),
    ]
    assert run_starts(rows) == {date(2026, 11, 30): early}


def test_rule_reject_days_are_the_days_production_rejected_by_rule():
    rows = [
        _stored(
            "rejected",
            note="rule-reject:no-title-token",
            # Fetched the evening before: the day is the run's, not the fetch's.
            fetched_at=datetime(2026, 11, 29, 22, tzinfo=UTC),
            linked_at=datetime(2026, 11, 30, 9, tzinfo=UTC),
        ),
        _stored("rejected", note="no-match", fetched_at=datetime(2026, 12, 1, 8, tzinfo=UTC)),
    ]
    assert rule_reject_days(rows) == {date(2026, 11, 30)}


def test_compare_verdicts_counts_matches_and_each_disagreement():
    same = _stored("linked", FILM_A)
    other = _stored("linked", FILM_A)
    both_reject = _stored("rejected", note="not-news:reaction")
    lost = _stored("linked", FILM_B)
    gained = _stored("rejected", note="mention")
    stale = _stored("rejected", note="stale-stage:casting")  # the cluster nulled the film
    zero = _stored("rejected", note="no-candidates")  # no model verdict
    undecided = _stored("linked", FILM_A)  # the replay's batch failed
    replayed = {
        same.story_id: FILM_A,
        other.story_id: FILM_B,
        both_reject.story_id: None,
        lost.story_id: None,
        gained.story_id: FILM_A,
        stale.story_id: FILM_A,
        zero.story_id: None,
    }
    check = compare_verdicts(
        [same, other, both_reject, lost, gained, stale, zero, undecided], replayed
    )
    assert check.compared == 5
    assert check.matched == 2
    assert check.outcomes == {
        "same film": 1,
        "different films": 1,
        "both reject": 1,
        "production links, replay rejects": 1,
        "production rejects, replay links": 1,
    }
    assert check.not_compared == {
        "production: stale-stage:*": 1,
        "production: no-candidates": 1,
        "replay: undecided": 1,
    }


def test_a_story_replays_on_the_day_production_linked_it_clamped_into_the_window():
    first, last = date(2026, 11, 30), date(2026, 12, 6)
    evening = _stored(
        "linked",
        FILM_A,
        fetched_at=datetime(2026, 11, 30, 22, tzinfo=UTC),
        linked_at=datetime(2026, 12, 1, 9, tzinfo=UTC),
    )
    never_judged = _stored("pending", fetched_at=datetime(2026, 12, 2, 8, tzinfo=UTC))
    unlinked = _stored(
        "rejected",
        note=ADMIN_UNLINK_NOTE,
        fetched_at=datetime(2026, 12, 3, 8, tzinfo=UTC),
        linked_at=datetime(2026, 12, 5, 15, tzinfo=UTC),
    )
    after_window = _stored(
        "linked",
        FILM_A,
        fetched_at=datetime(2026, 12, 6, 23, tzinfo=UTC),
        linked_at=datetime(2026, 12, 7, 9, tzinfo=UTC),
    )
    assert replay_days([evening, never_judged, unlinked, after_window], first, last) == {
        evening.story_id: date(2026, 12, 1),
        never_judged.story_id: date(2026, 12, 2),
        unlinked.story_id: date(2026, 12, 3),
        after_window.story_id: last,
    }
