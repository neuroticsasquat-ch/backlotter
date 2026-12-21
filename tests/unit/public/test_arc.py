from datetime import date, timedelta

import pytest

from upmovies.public.arc import derive_arc_stage, most_significant_event_type, ordered_event_types

TODAY = date(2026, 12, 16)
YESTERDAY = TODAY - timedelta(days=1)
TOMORROW = TODAY + timedelta(days=1)


def test_status_baselines():
    assert derive_arc_stage("Rumored", opening=None, today=TODAY) == "in_development"
    assert derive_arc_stage("Planned", opening=None, today=TODAY) == "in_development"
    assert derive_arc_stage("In Production", opening=None, today=TODAY) == "shooting"
    assert derive_arc_stage("Post Production", opening=None, today=TODAY) == "wrapped"
    assert derive_arc_stage("Released", opening=None, today=TODAY) == "released"
    assert derive_arc_stage("Canceled", opening=None, today=TODAY) == "canceled"


def test_unknown_or_none_status_floors_to_in_development():
    """The weakest stage claims the least (NEU-3083, D-3)."""
    assert derive_arc_stage(None, opening=None, today=TODAY) == "in_development"
    assert derive_arc_stage("Whatever", opening=None, today=TODAY) == "in_development"


@pytest.mark.parametrize("status", ["Rumored", "Planned", None, "Whatever"])
def test_a_film_before_its_shoot_is_in_development_with_or_without_an_opening_ahead(status):
    """NEU-3083: no film is ever in an Announced stage. A dated film in development keeps its
    stage until its opening comes."""
    assert derive_arc_stage(status, opening=None, today=TODAY) == "in_development"
    assert derive_arc_stage(status, opening=TOMORROW, today=TODAY) == "in_development"
    assert derive_arc_stage(status, opening=TODAY, today=TODAY) == "released"
    assert derive_arc_stage(status, opening=YESTERDAY, today=TODAY) == "released"


def test_most_significant_picks_highest_ranked_type():
    assert most_significant_event_type(["announced", "casting", "trailer"]) == "trailer"
    assert most_significant_event_type(["casting", "release_date"]) == "release_date"
    assert most_significant_event_type(["production_start", "production_wrap"]) == "production_wrap"


def test_most_significant_is_order_independent():
    assert most_significant_event_type(["trailer", "announced"]) == "trailer"
    assert most_significant_event_type(["announced", "trailer"]) == "trailer"


def test_most_significant_single_type():
    assert most_significant_event_type(["casting"]) == "casting"


def test_most_significant_other_ranks_below_announced():
    assert most_significant_event_type(["announced", "other"]) == "announced"


def test_most_significant_other_only():
    assert most_significant_event_type(["other"]) == "other"
    assert most_significant_event_type(["other", "other"]) == "other"


def test_most_significant_first_look_ranks_below_arc_types():
    # first_look ranks like other (-1): loses to any arc-stage type, wins when alone.
    assert most_significant_event_type(["casting", "first_look"]) == "casting"
    assert most_significant_event_type(["first_look"]) == "first_look"


def test_crew_attached_ranks_with_announced():
    """Unregistered it would fall to the -1 fallback and rank beneath every arc type — a
    director attaching would lose to anything it shared a day with (NEU-1083)."""
    assert most_significant_event_type(["crew_attached", "other"]) == "crew_attached"
    assert most_significant_event_type(["crew_attached", "casting"]) == "casting"
    assert most_significant_event_type(["crew_attached"]) == "crew_attached"


def test_canceled_outranks_every_other_beat_on_its_day():
    """Terminal (EF-6, NEU-1435): a film being called off is the whole of what a day carrying
    it is about. `now_available` is the highest-ranked type otherwise, so beating it is the
    property worth pinning."""
    assert most_significant_event_type(["canceled", "now_available"]) == "canceled"
    assert most_significant_event_type(["trailer", "canceled", "casting"]) == "canceled"
    assert most_significant_event_type(["canceled"]) == "canceled"


def test_a_canceled_film_is_in_the_canceled_stage():
    """UX-8 (NEU-3063): a film TMDB marks `Canceled` reads as Canceled, not the stage
    floor, which had every canceled film's page saying Announced beside its own "The film has
    been canceled" update."""
    assert derive_arc_stage("Canceled", opening=None, today=TODAY) == "canceled"


def test_crew_attached_does_not_move_the_arc_stage():
    """`derive_arc_stage` stays status-only (NEU-452): a catalog event is not a status, any
    more than a news event is."""
    assert derive_arc_stage("Planned", opening=None, today=TODAY) == "in_development"
    assert derive_arc_stage("In Production", opening=None, today=TODAY) == "shooting"


def test_ordered_event_types_most_significant_first():
    assert ordered_event_types(["casting", "trailer", "announced"]) == [
        "trailer",
        "casting",
        "announced",
    ]


def test_ordered_event_types_dedupes():
    assert ordered_event_types(["casting", "casting", "trailer"]) == ["trailer", "casting"]


def test_ordered_event_types_breaks_rank_ties_alphabetically():
    """`first_look` and `other` share the -1 fallback rank, so rank alone leaves their order
    up to whatever Postgres' array_agg happened to return. The alphabetical tie-break keeps
    the rendered label row stable between requests."""
    assert ordered_event_types(["other", "first_look"]) == ["first_look", "other"]
    assert ordered_event_types(["first_look", "other"]) == ["first_look", "other"]


def test_ordered_event_types_leads_with_the_most_significant_type():
    for types in (["announced", "casting", "trailer"], ["other"], ["crew_attached", "casting"]):
        assert ordered_event_types(types)[0] == most_significant_event_type(types)


def test_ordered_event_types_empty():
    assert ordered_event_types([]) == []


def test_now_available_outranks_the_date_that_promised_it():
    """A film landing at home is the beat of its day (D-28): a `now_available` card leads over
    the `release_date` card that announced the date, and over anything else a film past its
    theatrical run can still raise."""
    assert most_significant_event_type(["release_date", "now_available"]) == "now_available"
    assert most_significant_event_type(["trailer", "now_available"]) == "now_available"


# NEU-3064: the stage reads the film's opening (`catalog.opening`) as well as its status.


@pytest.mark.parametrize("opening", [YESTERDAY, TODAY, TOMORROW, None])
def test_a_canceled_film_is_canceled_whatever_its_opening(opening):
    assert derive_arc_stage("Canceled", opening=opening, today=TODAY) == "canceled"


@pytest.mark.parametrize("opening", [YESTERDAY, TODAY])
@pytest.mark.parametrize(
    "status", ["Rumored", "Planned", "In Production", "Post Production", "Released", None]
)
def test_a_film_whose_opening_has_come_is_released_whatever_its_status(status, opening):
    """Opening day counts: the stage turns Released on the day itself."""
    assert derive_arc_stage(status, opening=opening, today=TODAY) == "released"


def test_a_released_film_whose_opening_is_ahead_reads_wrapped():
    """TMDB marks a film Released after a premiere or an opening abroad."""
    assert derive_arc_stage("Released", opening=TOMORROW, today=TODAY) == "wrapped"


@pytest.mark.parametrize(
    ("status", "stage"),
    [
        ("Rumored", "in_development"),
        ("Planned", "in_development"),
        ("In Production", "shooting"),
        ("Post Production", "wrapped"),
    ],
)
def test_any_other_status_with_an_opening_ahead_keeps_its_mapping(status, stage):
    assert derive_arc_stage(status, opening=TOMORROW, today=TODAY) == stage


def test_a_released_film_with_no_opening_stays_released():
    """Streaming and premiere-only films keep TMDB's word."""
    assert derive_arc_stage("Released", opening=None, today=TODAY) == "released"
