"""The sweep's enumerate phase end to end against a mocked TMDB: what it reaches, what it
admits (nothing, until a tranche is opened), and how it behaves when TMDB misbehaves.

The admitting-nothing case is the one that ships (NEU-1077), so it is asserted as a
*catalog* fact — no film row appears — rather than by trusting a counter.
"""

from collections import Counter
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
import respx
from sqlalchemy import func, select

from tests.fixtures.catalog import add_credit, add_film
from tests.fixtures.tmdb import (
    make_credit_entry,
    make_details,
    make_movie_export,
    make_person_movie_credits,
)
from upmovies.catalog.models import Film, FilmAlternativeTitle, FilmCredit, Person
from upmovies.ingest.models import IngestRun, SweepCreditsSnapshot
from upmovies.ingest.sweep import (
    AdmissionTranches,
    CollectionEventResult,
    CompanyEventResult,
    ConfirmEventResult,
    CreditDetachmentResult,
    CreditEventResult,
    FieldEventResult,
    RefreshResult,
    ReleaseEventResult,
    run_sweep_enumerate,
    sweep_detail,
)
from upmovies.ingest.sweep.snapshots import RewalkSchedule
from upmovies.ingest.tmdb.export import MovieExportSource, export_url
from upmovies.ingest.tmdb.schemas import TMDBMovieDetails
from upmovies.ingest.tmdb.upsert import upsert_film

BASE_URL = "https://api.themoviedb.org/3"
EXCLUDED = frozenset({"Released", "Canceled"})
TODAY = date(2026, 8, 10)
DORMANCY_DAYS = 365
REUSE_HOURS = 12
# The tests written before the weekly walk run the daily one, which is what a one-day cycle is
# (`RewalkSchedule`); the ones after NEU-2704 pass `WEEK` and say so.
DAILY = 1
WEEK = 7
DATED = TODAY + timedelta(days=90)

DIRECTORS_ONLY = AdmissionTranches(enabled=True, directors=True)
WRITERS_ONLY = AdmissionTranches(enabled=True, writers=True)
DIRECTORS_AND_WRITERS = AdmissionTranches(enabled=True, directors=True, writers=True)
CAST_ONLY = AdmissionTranches(enabled=True, cast=True)


async def _seed_director(session, person_id: int = 10, film_tmdb_id: int = 1):
    film = await add_film(session, film_tmdb_id, release_date=DATED)
    await add_credit(
        session, film, person_id, credit_type="crew", department="Directing", job="Director"
    )
    return film


def _mock_credits(person_id: int, **kwargs):
    return respx.get(f"{BASE_URL}/person/{person_id}/movie_credits").mock(
        return_value=httpx.Response(200, json=make_person_movie_credits(person_id, **kwargs))
    )


def _mock_details(tmdb_id: int, **overrides):
    return respx.get(f"{BASE_URL}/movie/{tmdb_id}").mock(
        return_value=httpx.Response(
            200, json=make_details(tmdb_id, release_date="", status="Planned", **overrides)
        )
    )


async def _run(session_factory, tmdb_client, run_id, **overrides):
    return await run_sweep_enumerate(
        session_factory=session_factory,
        client=tmdb_client,
        run_id=run_id,
        today=TODAY,
        excluded_statuses=EXCLUDED,
        dormancy_days=DORMANCY_DAYS,
        **{
            "tranches": AdmissionTranches(),
            "corroboration_threshold": 1,
            "reuse_hours": REUSE_HOURS,
            "rewalk_days": DAILY,
            "export_source": None,
            **overrides,
        },
    )


async def _run_row(session, run_id) -> IngestRun:
    return await session.get(IngestRun, run_id, populate_existing=True)


async def _film_count(session) -> int:
    return (await session.execute(select(func.count()).select_from(Film))).scalar_one()


@respx.mock
async def test_finds_candidates_and_admits_none_while_every_tranche_is_off(
    session, session_factory, tmdb_client, run_id
):
    await _seed_director(session)
    await session.commit()
    before = await _film_count(session)
    _mock_credits(10, crew=[make_credit_entry(100, department="Directing", job="Director")])
    _mock_details(100)

    result = await _run(session_factory, tmdb_client, run_id)

    assert result.seed_people == 1
    assert result.candidates_found == 1
    assert result.withheld == 1
    assert result.admitted == 0
    assert await _film_count(session) == before
    row = await _run_row(session, run_id)
    assert (row.items_processed, row.items_failed) == (0, 0)


@respx.mock
async def test_a_pass_that_admits_nothing_still_reports_itself_alive(
    session, session_factory, tmdb_client, run_id
):
    """The silent-stretch case that caused the 2026-08-11 incident (NEU-1117): with every
    tranche closed the phase records no progress at all, yet it is working. The heartbeat
    has to advance `last_progress_at` anyway, or the staleness sweep reads it as an orphan.
    """
    await _seed_director(session)
    await session.commit()
    _mock_credits(10, crew=[make_credit_entry(100, department="Directing", job="Director")])
    _mock_details(100)

    result = await _run(session_factory, tmdb_client, run_id)

    assert result.admitted == 0
    row = await _run_row(session, run_id)
    assert (row.items_processed, row.items_failed) == (0, 0)
    assert row.last_progress_at is not None


@respx.mock
async def test_an_open_tranche_admits_and_counts_the_film(
    session, session_factory, tmdb_client, run_id
):
    await _seed_director(session)
    await session.commit()
    _mock_credits(10, crew=[make_credit_entry(100, department="Directing", job="Director")])
    _mock_details(100, title="Untitled Project")

    result = await _run(session_factory, tmdb_client, run_id, tranches=DIRECTORS_ONLY)

    assert (result.admitted, result.withheld) == (1, 0)
    admitted = (await session.execute(select(Film).where(Film.tmdb_id == 100))).scalar_one()
    assert admitted.title == "Untitled Project"
    assert (await _run_row(session, run_id)).items_processed == 1


@respx.mock
async def test_a_closed_tranche_withholds_a_candidate_reached_only_at_that_grade(
    session, session_factory, tmdb_client, run_id
):
    """The ramp is per seed grade: with directors open and cast still closed, a film
    reached only through a top-billed credit waits (§7.4)."""
    film = await add_film(session, 1, release_date=DATED)
    await add_credit(session, film, 11, credit_type="cast", department="Acting", credit_order=0)
    await session.commit()
    _mock_credits(11, cast=[make_credit_entry(100, order=0)])
    _mock_details(100)

    result = await _run(session_factory, tmdb_client, run_id, tranches=DIRECTORS_ONLY)

    assert (result.admitted, result.withheld) == (0, 1)
    assert await _film_count(session) == 1


@respx.mock
async def test_tracks_distinct_seed_people_per_candidate(
    session, session_factory, tmdb_client, run_id
):
    """`seed_attachment_count` is what the corroboration threshold will read (§4.2), so it
    counts corroborating *people* — one person credited twice is one attachment."""
    film = await _seed_director(session)
    await add_credit(session, film, 11, credit_type="cast", department="Acting", credit_order=0)
    await session.commit()
    _mock_credits(
        10,
        crew=[
            make_credit_entry(100, department="Directing", job="Director"),
            make_credit_entry(100, department="Writing", job="Writer"),
        ],
    )
    _mock_credits(11, cast=[make_credit_entry(100, order=0), make_credit_entry(101, order=1)])
    _mock_details(100)
    _mock_details(101)

    result = await _run(session_factory, tmdb_client, run_id)

    assert result.attachment_histogram == {1: 1, 2: 1}


@respx.mock
async def test_a_film_already_in_the_catalog_costs_no_details_fetch(
    session, session_factory, tmdb_client, run_id
):
    await _seed_director(session)
    await add_film(session, 500, release_date=None, status="Planned")
    await session.commit()
    _mock_credits(10, crew=[make_credit_entry(500, department="Directing", job="Director")])
    details = respx.get(f"{BASE_URL}/movie/500")

    result = await _run(session_factory, tmdb_client, run_id, tranches=DIRECTORS_ONLY)

    assert not details.called
    assert result.skipped_already_known == 1
    assert result.admitted == 0


@respx.mock
async def test_drops_a_candidate_the_details_reveal_to_be_dated(
    session, session_factory, tmdb_client, run_id
):
    # A credits entry can omit a release date that `/movie/{id}` carries; a dated film
    # belongs to discover, not to the sweep.
    await _seed_director(session)
    await session.commit()
    _mock_credits(10, crew=[make_credit_entry(100, department="Directing", job="Director")])
    respx.get(f"{BASE_URL}/movie/100").mock(
        return_value=httpx.Response(
            200, json=make_details(100, status="Planned", release_date="2027-09-01")
        )
    )

    result = await _run(session_factory, tmdb_client, run_id, tranches=DIRECTORS_ONLY)

    assert result.skipped_dated_on_details == 1
    assert await _film_count(session) == 1


@pytest.mark.parametrize("status", ["Released", "Canceled"])
@respx.mock
async def test_drops_excluded_statuses_through_classify_skip(
    session, session_factory, tmdb_client, run_id, status
):
    await _seed_director(session)
    await session.commit()
    _mock_credits(10, crew=[make_credit_entry(100, department="Directing", job="Director")])
    respx.get(f"{BASE_URL}/movie/100").mock(
        return_value=httpx.Response(200, json=make_details(100, status=status, release_date=""))
    )

    result = await _run(session_factory, tmdb_client, run_id, tranches=DIRECTORS_ONLY)

    assert result.skipped_excluded_status == 1
    assert await _film_count(session) == 1


@respx.mock
async def test_a_short_undated_film_is_not_dropped_for_its_runtime(
    session, session_factory, tmdb_client, run_id
):
    """The admission bar is status only (§4.1). Undated films rarely carry a real runtime,
    and the discover pipeline's short-film rule would reject them on a zero."""
    await _seed_director(session)
    await session.commit()
    _mock_credits(10, crew=[make_credit_entry(100, department="Directing", job="Director")])
    _mock_details(100, runtime=0)

    result = await _run(session_factory, tmdb_client, run_id, tranches=DIRECTORS_ONLY)

    assert result.admitted == 1


@respx.mock
async def test_one_unreachable_person_does_not_cost_the_rest(
    session, session_factory, tmdb_client, run_id
):
    """A 503 — TMDB is up but this request is not getting through. Contrast
    `test_a_404_person_is_missing_not_failed`: a deleted person is not a failure at all."""
    film = await _seed_director(session)
    await add_credit(session, film, 11, credit_type="cast", department="Acting", credit_order=0)
    await session.commit()
    respx.get(f"{BASE_URL}/person/10/movie_credits").mock(return_value=httpx.Response(503))
    _mock_credits(11, cast=[make_credit_entry(100, order=0)])
    _mock_details(100)

    result = await _run(session_factory, tmdb_client, run_id)

    assert result.person_failures == 1
    assert result.candidates_found == 1
    assert (await _run_row(session, run_id)).items_failed == 1


@respx.mock
async def test_one_unjudgeable_candidate_does_not_roll_back_an_earlier_admission(
    session, session_factory, tmdb_client, run_id
):
    """Commits are per item, so the film admitted before the failure survives it."""
    await _seed_director(session)
    await session.commit()
    _mock_credits(
        10,
        crew=[
            make_credit_entry(100, department="Directing", job="Director"),
            make_credit_entry(101, department="Directing", job="Director"),
        ],
    )
    _mock_details(100)
    respx.get(f"{BASE_URL}/movie/101").mock(return_value=httpx.Response(500))

    result = await _run(session_factory, tmdb_client, run_id, tranches=DIRECTORS_ONLY)

    assert result.candidate_failures == 1
    assert result.admitted == 1
    assert (await session.execute(select(Film.tmdb_id).where(Film.tmdb_id == 100))).scalar_one()
    row = await _run_row(session, run_id)
    assert (row.items_processed, row.items_failed) == (1, 1)


@respx.mock
async def test_aborts_after_consecutive_failures_and_leaves_the_run_open(
    session, session_factory, tmdb_client, run_id
):
    """A TMDB outage stops the sweep rather than burning 7,519 requests on it. The run
    stays `running`: one row covers both phases, so the terminal status is the
    entrypoint's to write (NEU-1079)."""
    film = await _seed_director(session)
    for person_id in (11, 12, 13):
        await add_credit(
            session, film, person_id, credit_type="cast", department="Acting", credit_order=0
        )
    await session.commit()
    for person_id in (10, 11, 12):
        respx.get(f"{BASE_URL}/person/{person_id}/movie_credits").mock(
            return_value=httpx.Response(500)
        )
    last = respx.get(f"{BASE_URL}/person/13/movie_credits")

    result = await _run(session_factory, tmdb_client, run_id, failure_threshold=3)

    assert result.aborted is True
    assert result.abort_error is not None
    assert not last.called, "the sweep must stop at the threshold, not merely report it"
    assert (await _run_row(session, run_id)).status == "running"


@respx.mock
async def test_a_success_resets_the_consecutive_failure_count(
    session, session_factory, tmdb_client, run_id
):
    film = await _seed_director(session)
    for person_id in (11, 12):
        await add_credit(
            session, film, person_id, credit_type="cast", department="Acting", credit_order=0
        )
    await session.commit()
    respx.get(f"{BASE_URL}/person/10/movie_credits").mock(return_value=httpx.Response(500))
    _mock_credits(11)
    respx.get(f"{BASE_URL}/person/12/movie_credits").mock(return_value=httpx.Response(500))

    result = await _run(session_factory, tmdb_client, run_id, failure_threshold=2)

    assert result.aborted is False
    assert result.person_failures == 2


@respx.mock
async def test_survives_a_malformed_credits_payload(session, session_factory, tmdb_client, run_id):
    # A 45-minute sweep must not die on one entry TMDB sent without a title.
    film = await _seed_director(session)
    await add_credit(session, film, 11, credit_type="cast", department="Acting", credit_order=0)
    await session.commit()
    respx.get(f"{BASE_URL}/person/10/movie_credits").mock(
        return_value=httpx.Response(200, json={"id": 10, "crew": [{"id": 100, "job": "Director"}]})
    )
    _mock_credits(11, cast=[make_credit_entry(101, order=0)])
    _mock_details(101)

    result = await _run(session_factory, tmdb_client, run_id)

    assert result.person_failures == 1
    assert result.candidates_found == 1


@respx.mock
async def test_a_candidate_below_the_corroboration_threshold_is_not_admitted(
    session, session_factory, tmdb_client, run_id
):
    """One attachment is the earliest signal the product sells and also what a speculative
    TMDB entry looks like (§4.2), so the bar is a configured constant rather than a
    judgement made in code."""
    await _seed_director(session)
    await session.commit()
    _mock_credits(10, crew=[make_credit_entry(100, department="Directing", job="Director")])
    _mock_details(100)

    result = await _run(
        session_factory,
        tmdb_client,
        run_id,
        tranches=DIRECTORS_ONLY,
        corroboration_threshold=2,
    )

    assert (result.admitted, result.skipped_below_corroboration) == (0, 1)
    assert result.withheld == 0, "withheld means an open tranche was missing, not a low count"
    assert await _film_count(session) == 1


@respx.mock
async def test_a_candidate_meeting_the_threshold_is_admitted(
    session, session_factory, tmdb_client, run_id
):
    """Two distinct seed people reach the film, one of them at an open grade."""
    film = await _seed_director(session)
    await add_credit(session, film, 11, credit_type="cast", department="Acting", credit_order=0)
    await session.commit()
    _mock_credits(10, crew=[make_credit_entry(100, department="Directing", job="Director")])
    _mock_credits(11, cast=[make_credit_entry(100, order=0)])
    _mock_details(100)

    result = await _run(
        session_factory,
        tmdb_client,
        run_id,
        tranches=DIRECTORS_ONLY,
        corroboration_threshold=2,
    )

    assert (result.admitted, result.skipped_below_corroboration) == (1, 0)


@respx.mock
async def test_the_attachment_histogram_still_counts_what_the_threshold_excluded(
    session, session_factory, tmdb_client, run_id
):
    """The histogram is what the M4 tuning ticket reads the threshold *off* (§4.3). Letting
    the current threshold truncate it would leave the next tuning pass unable to see that it
    should be lowered."""
    await _seed_director(session)
    await session.commit()
    _mock_credits(10, crew=[make_credit_entry(100, department="Directing", job="Director")])
    _mock_details(100)

    result = await _run(
        session_factory,
        tmdb_client,
        run_id,
        tranches=DIRECTORS_ONLY,
        corroboration_threshold=2,
    )

    assert result.attachment_histogram == {1: 1}
    # Asserted through the detail line too: the histogram is durable only if it survives
    # into `ingest_run.detail`, and that is the surface the tuning pass actually reads.
    assert "seed attachments: 1×1" in sweep_detail(
        result,
        RefreshResult(),
        FieldEventResult(),
        CreditEventResult(),
        CreditDetachmentResult(),
        ReleaseEventResult(),
        CompanyEventResult(),
        CollectionEventResult(),
        ConfirmEventResult(),
    )


@respx.mock
async def test_a_candidate_reached_only_through_a_writer_waits_for_its_tranche(
    session, session_factory, tmdb_client, run_id
):
    """Directors open, writers still closed: the ramp is per seed grade, and the role that
    matters is the one held *on the candidate film* (§4.1, §7.4)."""
    film = await add_film(session, 1, release_date=DATED)
    await add_credit(session, film, 11, credit_type="crew", department="Writing", job="Writer")
    await session.commit()
    _mock_credits(11, crew=[make_credit_entry(100, department="Writing", job="Writer")])
    _mock_details(100)

    result = await _run(session_factory, tmdb_client, run_id, tranches=DIRECTORS_ONLY)

    assert (result.admitted, result.withheld) == (0, 1)
    assert await _film_count(session) == 1
    # A closed tranche withholds the film but must not hide it from the distribution: this
    # line is the answer to what opening the writers tranche would admit (NEU-1089).
    assert "seed attachments: 1×1" in sweep_detail(
        result,
        RefreshResult(),
        FieldEventResult(),
        CreditEventResult(),
        CreditDetachmentResult(),
        ReleaseEventResult(),
        CompanyEventResult(),
        CollectionEventResult(),
        ConfirmEventResult(),
    )


@pytest.mark.parametrize("job", ["Writer", "Screenplay"])
@respx.mock
async def test_the_writers_tranche_admits_a_candidate_reached_only_through_a_writer(
    session, session_factory, tmdb_client, run_id, job
):
    """The other half of the step above — same candidate, same seed person, and the flag is
    the only thing that changed (NEU-1089). Both writing jobs are the same seed grade
    (§3.2), so `Screenplay` starts admitting films for the first time with this tranche.
    """
    film = await add_film(session, 1, release_date=DATED)
    await add_credit(session, film, 11, credit_type="crew", department="Writing", job=job)
    await session.commit()
    _mock_credits(11, crew=[make_credit_entry(100, department="Writing", job=job)])
    _mock_details(100, title="Untitled Script")

    result = await _run(session_factory, tmdb_client, run_id, tranches=WRITERS_ONLY)

    assert (result.admitted, result.withheld) == (1, 0)
    admitted = (await session.execute(select(Film).where(Film.tmdb_id == 100))).scalar_one()
    assert admitted.title == "Untitled Script"


@pytest.mark.parametrize(
    ("tranches", "expected"), [(DIRECTORS_ONLY, (0, 1)), (WRITERS_ONLY, (1, 0))]
)
@respx.mock
async def test_a_director_seed_who_only_wrote_the_candidate_is_a_writers_admission(
    session, session_factory, tmdb_client, run_id, tranches, expected
):
    """The grade that admits is the one held *on the candidate film*, not the one that made
    the person a seed (§4.1 rule 2) — a director whose next project is one they only wrote
    is a writers admission. Were it read off the person instead, the directors tranche would
    have been admitting writer-reached films all along and the ramp would measure nothing.
    """
    await _seed_director(session)
    await session.commit()
    _mock_credits(10, crew=[make_credit_entry(100, department="Writing", job="Writer")])
    _mock_details(100)

    result = await _run(session_factory, tmdb_client, run_id, tranches=tranches)

    assert (result.admitted, result.withheld) == expected


@pytest.mark.parametrize(
    ("tranches", "admitted_ids", "counts"),
    [(DIRECTORS_ONLY, [100], (1, 1)), (DIRECTORS_AND_WRITERS, [100, 101], (2, 0))],
)
@respx.mock
async def test_opening_writers_admits_the_writer_reached_film_and_nothing_else_changes(
    session, session_factory, tmdb_client, run_id, tranches, admitted_ids, counts
):
    """The ramp only measures anything if each step is additive (§7.4): opening writers adds
    the film a writer reached and leaves the director-reached one exactly as it was, so a
    precision drop after the flip names the grade that caused it."""
    film = await _seed_director(session)
    await add_credit(session, film, 11, credit_type="crew", department="Writing", job="Writer")
    await session.commit()
    _mock_credits(10, crew=[make_credit_entry(100, department="Directing", job="Director")])
    _mock_credits(11, crew=[make_credit_entry(101, department="Writing", job="Writer")])
    _mock_details(100)
    _mock_details(101)

    result = await _run(session_factory, tmdb_client, run_id, tranches=tranches)

    admitted = (
        (
            await session.execute(
                select(Film.tmdb_id).where(Film.tmdb_id.in_([100, 101])).order_by(Film.tmdb_id)
            )
        )
        .scalars()
        .all()
    )
    assert admitted == admitted_ids
    assert (result.admitted, result.withheld) == counts


@respx.mock
async def test_the_cast_tranche_admits_a_candidate_reached_at_the_fifth_billing(
    session, session_factory, tmdb_client, run_id
):
    """`order` is 0-indexed, so 4 is the fifth billing — the last one inside the cut, and
    the boundary the whole grade turns on (§3.2, NEU-1090)."""
    film = await add_film(session, 1, release_date=DATED)
    await add_credit(session, film, 11, credit_type="cast", department="Acting", credit_order=4)
    await session.commit()
    _mock_credits(11, cast=[make_credit_entry(100, order=4)])
    _mock_details(100, title="Untitled Ensemble Picture")

    result = await _run(session_factory, tmdb_client, run_id, tranches=CAST_ONLY)

    assert (result.admitted, result.withheld) == (1, 0)
    admitted = (await session.execute(select(Film).where(Film.tmdb_id == 100))).scalar_one()
    assert admitted.title == "Untitled Ensemble Picture"


@respx.mock
async def test_a_sixth_billed_credit_is_never_reached_rather_than_withheld(
    session, session_factory, tmdb_client, run_id
):
    """The other half of the boundary, and it fails *earlier* than a closed tranche does: a
    sixth-billed credit is not seed grade at all, so the film is never a candidate. That
    distinction is the one the run's detail line reports — `no_tranche` says "an operator
    could open this", and a film outside the billing cut is not that. Opening every tranche
    must not reach it either, which is what separates the cut from the ramp."""
    film = await add_film(session, 1, release_date=DATED)
    await add_credit(session, film, 11, credit_type="cast", department="Acting", credit_order=0)
    await session.commit()
    _mock_credits(11, cast=[make_credit_entry(100, order=5)])
    details = respx.get(f"{BASE_URL}/movie/100")

    result = await _run(
        session_factory,
        tmdb_client,
        run_id,
        tranches=AdmissionTranches(enabled=True, directors=True, writers=True, cast=True),
    )

    assert (result.candidates_found, result.admitted, result.withheld) == (0, 0, 0)
    assert not details.called, "an unreached candidate must not cost a details fetch"
    assert await _film_count(session) == 1


@respx.mock
async def test_the_master_flag_off_admits_nothing_however_the_tranches_are_set(
    session, session_factory, tmdb_client, run_id
):
    """`SWEEP_ENABLED` is the rollback, kept separate from the ramp on purpose (§7.3): one
    move has to stop admission without anyone having to remember which tranches were open."""
    await _seed_director(session)
    await session.commit()
    _mock_credits(10, crew=[make_credit_entry(100, department="Directing", job="Director")])
    _mock_details(100)

    result = await _run(
        session_factory,
        tmdb_client,
        run_id,
        tranches=AdmissionTranches(enabled=False, directors=True, writers=True, cast=True),
    )

    assert (result.admitted, result.withheld) == (0, 1)
    assert await _film_count(session) == 1


@respx.mock
async def test_admission_lands_the_alternative_titles_the_retrieval_index_needs(
    session, session_factory, tmdb_client, run_id
):
    """Admission is a full `movie_details` fetch, not a stub row: the link stage's candidate
    retrieval matches on alternative titles, and credits are what make the admitted film
    contribute its own seed people back on the next sweep (§3.3)."""
    await _seed_director(session)
    await session.commit()
    _mock_credits(10, crew=[make_credit_entry(100, department="Directing", job="Director")])
    respx.get(f"{BASE_URL}/movie/100").mock(
        return_value=httpx.Response(
            200,
            json=make_details(
                100,
                release_date="",
                status="Planned",
                alternative_titles={
                    "titles": [{"iso_3166_1": "FR", "title": "Projet Sans Titre", "type": ""}]
                },
                credits={
                    "cast": [],
                    "crew": [
                        {
                            "id": 10,
                            "name": "Person 10",
                            "credit_id": "c-100-10",
                            "department": "Directing",
                            "job": "Director",
                        }
                    ],
                },
            ),
        )
    )

    result = await _run(session_factory, tmdb_client, run_id, tranches=DIRECTORS_ONLY)

    assert result.admitted == 1
    admitted = (await session.execute(select(Film).where(Film.tmdb_id == 100))).scalar_one()
    titles = (
        (
            await session.execute(
                select(FilmAlternativeTitle.title).where(
                    FilmAlternativeTitle.film_id == admitted.id
                )
            )
        )
        .scalars()
        .all()
    )
    assert titles == ["Projet Sans Titre"]
    jobs = (
        (await session.execute(select(FilmCredit.job).where(FilmCredit.film_id == admitted.id)))
        .scalars()
        .all()
    )
    assert jobs == ["Director"]


@respx.mock
async def test_a_closed_tranche_is_reported_ahead_of_a_low_attachment_count(
    session, session_factory, tmdb_client, run_id
):
    """A candidate can fail both gates, and the run's `detail` line reports one reason per
    candidate — so which one it names matters. The closed tranche is the operator's own
    setting and the threshold was never consulted, so reporting `corroboration` here would
    read as a verdict on the film that the sweep never actually reached."""
    await _seed_director(session)
    await session.commit()
    _mock_credits(10, crew=[make_credit_entry(100, department="Directing", job="Director")])
    _mock_details(100)

    result = await _run(
        session_factory,
        tmdb_client,
        run_id,
        tranches=AdmissionTranches(),
        corroboration_threshold=2,
    )

    assert (result.withheld, result.skipped_below_corroboration) == (1, 0)
    assert result.skip_counts == {"no_tranche": 1}


# --- A person or candidate TMDB has deleted is terminal, not an outage (NEU-1124) ---


@respx.mock
async def test_a_404_person_is_missing_not_failed(session, session_factory, tmdb_client, run_id):
    """~50 of these fire on every production run. Reported as failures they read as a flaky
    TMDB, and they sit one unlucky ordering away from aborting the phase outright."""
    film = await _seed_director(session)
    await add_credit(session, film, 11, credit_type="cast", department="Acting", credit_order=0)
    await session.commit()
    respx.get(f"{BASE_URL}/person/10/movie_credits").mock(return_value=httpx.Response(404))
    _mock_credits(11, cast=[make_credit_entry(100, order=0)])
    _mock_details(100)

    result = await _run(session_factory, tmdb_client, run_id)

    assert (result.person_missing, result.person_failures) == (1, 0)
    assert result.candidates_found == 1, "the other person's filmography is still read"
    assert (await _run_row(session, run_id)).items_failed == 0
    person = await session.get(Person, 10, populate_existing=True)
    assert person.tmdb_missing_at is not None, "the dead seed person is tombstoned"


@respx.mock
async def test_a_tombstoned_person_leaves_the_seed_set(
    session, session_factory, tmdb_client, run_id
):
    """The half that stops the daily cost. Their credit rows are ours and outlive the person
    record upstream, so without the tombstone the dead filmography is requested every run."""
    await _seed_director(session)
    await session.commit()
    route = respx.get(f"{BASE_URL}/person/10/movie_credits").mock(return_value=httpx.Response(404))

    first = await _run(session_factory, tmdb_client, run_id)
    assert first.seed_people == 1

    second = await _run(session_factory, tmdb_client, run_id)

    assert second.seed_people == 0, "a tombstoned person is no longer a seed"
    assert route.call_count == 1, "a dead person id costs one request, not one per run"


@respx.mock
async def test_a_person_tmdb_names_again_returns_to_the_seed_set(
    session, session_factory, tmdb_client, run_id
):
    """No cadence needed on this side: the person upsert that runs on every film ingest is
    what clears the tombstone, so a restored person comes back on their own."""
    film = await _seed_director(session)
    await session.commit()
    respx.get(f"{BASE_URL}/person/10/movie_credits").mock(return_value=httpx.Response(404))
    await _run(session_factory, tmdb_client, run_id)
    assert (await _run(session_factory, tmdb_client, run_id)).seed_people == 0

    # TMDB names them in a film's credits again — the ordinary ingest path.
    async with session_factory() as s:
        await upsert_film(
            s,
            TMDBMovieDetails.model_validate(
                make_details(
                    film.tmdb_id,
                    credits={
                        "cast": [],
                        "crew": [
                            {
                                "id": 10,
                                "name": "Person 10",
                                "job": "Director",
                                "department": "Directing",
                                "credit_id": "c-restored",
                            }
                        ],
                    },
                )
            ),
        )
        await s.commit()

    person = await session.get(Person, 10, populate_existing=True)
    assert person.tmdb_missing_at is None, "the upsert cleared the tombstone"


@respx.mock
async def test_a_whole_seed_set_of_404s_does_not_abort_the_phase(
    session, session_factory, tmdb_client, run_id
):
    film = await _seed_director(session)
    for person_id in range(20, 35):
        await add_credit(
            session, film, person_id, credit_type="cast", department="Acting", credit_order=0
        )
        respx.get(f"{BASE_URL}/person/{person_id}/movie_credits").mock(
            return_value=httpx.Response(404)
        )
    respx.get(f"{BASE_URL}/person/10/movie_credits").mock(return_value=httpx.Response(404))
    await session.commit()

    result = await _run(session_factory, tmdb_client, run_id, failure_threshold=10)

    assert not result.aborted
    assert result.person_missing == 16
    assert result.person_failures == 0


@respx.mock
async def test_a_404_candidate_is_skipped_as_missing(session, session_factory, tmdb_client, run_id):
    """Deleted between the credits read and the details fetch. Nothing is tombstoned — the
    film was never admitted, so there is no catalog row to mark."""
    await _seed_director(session)
    await session.commit()
    _mock_credits(10, crew=[make_credit_entry(100, job="Director")])
    respx.get(f"{BASE_URL}/movie/100").mock(return_value=httpx.Response(404))

    result = await _run(session_factory, tmdb_client, run_id, tranches=DIRECTORS_ONLY)

    assert result.skipped_missing == 1
    assert result.candidate_failures == 0
    assert not result.aborted
    assert result.skip_counts["missing"] == 1


# ── The followed tranche (D-50) ───────────────────────────────────────────────

FOLLOWED_ONLY = AdmissionTranches(enabled=True, followed=True)


async def _follow_person(session, person_id: int, *, email: str = "wide@example.com"):
    from upmovies.app import passwords
    from upmovies.app.models import Follow, User

    user = User(
        email=email,
        password_hash=passwords.hash_password("hunter2hunter2"),
        display_name="Wide Follower",
    )
    session.add(user)
    await session.flush()
    session.add(
        Follow(
            user_id=user.id,
            entity_type="person",
            entity_id=str(person_id),
            source="manual",
        )
    )
    await session.flush()


@respx.mock
async def test_a_followed_person_is_enumerated_without_being_a_seed(
    session, session_factory, tmdb_client, run_id
):
    """A follow is its own admission rule (D-50): nobody holds a seed-grade credit anywhere,
    so the seed query returns nothing and the whole enumeration is the follow."""
    session.add(Person(id=20, name="A Cinematographer"))
    await _follow_person(session, 20)
    await session.commit()
    _mock_credits(20, crew=[make_credit_entry(100, department="Camera", job="Cinematographer")])
    _mock_details(100)

    result = await _run(session_factory, tmdb_client, run_id, tranches=FOLLOWED_ONLY)

    assert result.seed_people == 1
    assert result.candidates_found == 1
    assert result.admitted == 1
    assert result.role_histogram == {"followed": 1}


@respx.mock
async def test_a_followed_persons_candidate_needs_its_own_tranche(
    session, session_factory, tmdb_client, run_id
):
    """The three seed-grade flags do not stand in for it, however wide open they are."""
    session.add(Person(id=20, name="A Cinematographer"))
    await _follow_person(session, 20)
    await session.commit()
    _mock_credits(20, crew=[make_credit_entry(100, department="Camera", job="Cinematographer")])
    _mock_details(100)

    result = await _run(
        session_factory,
        tmdb_client,
        run_id,
        tranches=AdmissionTranches(enabled=True, directors=True, writers=True, cast=True),
    )

    assert (result.candidates_found, result.withheld, result.admitted) == (1, 1, 0)
    assert await _film_count(session) == 0


@respx.mock
async def test_a_company_follow_enumerates_nobody(session, session_factory, tmdb_client, run_id):
    """Only *person* follows join the enumeration set. EF-1 left the follow with no tier to
    narrow by, so `entity_type` is the whole filter — and a studio follow names a company id,
    which is not a person id however numeric it looks. Enumerating it would ask TMDB for the
    filmography of whoever happens to hold person 20."""
    from upmovies.app import passwords
    from upmovies.app.models import Follow, User

    session.add(Person(id=20, name="A Cinematographer"))
    user = User(
        email="studio@example.com",
        password_hash=passwords.hash_password("hunter2hunter2"),
        display_name="Studio Follower",
    )
    session.add(user)
    await session.flush()
    session.add(
        Follow(
            user_id=user.id,
            entity_type="company",
            entity_id="20",
            source="manual",
        )
    )
    await session.commit()

    result = await _run(session_factory, tmdb_client, run_id, tranches=FOLLOWED_ONLY)

    assert result.seed_people == 0


@respx.mock
async def test_a_tombstoned_followed_person_is_skipped(
    session, session_factory, tmdb_client, run_id
):
    """`tmdb_missing_at` excludes both halves of the set: TMDB has deleted them, so their
    filmography is a request that answers 404 on every run forever (NEU-1124)."""
    from datetime import UTC, datetime

    session.add(Person(id=20, name="Gone", tmdb_missing_at=datetime(2026, 1, 1, tzinfo=UTC)))
    await _follow_person(session, 20)
    await session.commit()

    result = await _run(session_factory, tmdb_client, run_id, tranches=FOLLOWED_ONLY)

    assert result.seed_people == 0


@respx.mock
async def test_a_followed_seed_person_is_enumerated_once_and_keeps_both_roles(
    session, session_factory, tmdb_client, run_id
):
    """Set union, not concatenation: one request, and their seed-grade credits still yield
    their own roles so the seed tranches judge those candidates as they always did."""
    await _seed_director(session, person_id=10)
    await _follow_person(session, 10)
    await session.commit()
    _mock_credits(
        10,
        crew=[
            make_credit_entry(100, department="Directing", job="Director"),
            make_credit_entry(101, department="Camera", job="Cinematographer"),
        ],
    )
    _mock_details(100)
    _mock_details(101)

    result = await _run(
        session_factory,
        tmdb_client,
        run_id,
        tranches=AdmissionTranches(enabled=True, directors=True),
    )

    assert result.seed_people == 1
    assert result.role_histogram == {"director": 1, "followed": 1}
    assert (result.admitted, result.withheld) == (1, 1)
    assert [
        f.tmdb_id for f in (await session.execute(select(Film).order_by(Film.tmdb_id))).scalars()
    ] == [1, 100]


@respx.mock
async def test_a_follow_the_catalog_holds_no_person_row_for_is_still_enumerated(
    session, session_factory, tmdb_client, run_id
):
    """The tombstone exclusion may only remove a person it can positively say is gone. The
    follow routes validate the id's shape, not its existence, and the importers write
    `entity_id` straight from their caller — so a follow with no `catalog.person` row behind
    it is exactly the case where the follow is the only evidence there is."""
    await _follow_person(session, 20)
    await session.commit()
    _mock_credits(20, crew=[make_credit_entry(100, department="Camera", job="Cinematographer")])
    _mock_details(100)

    result = await _run(session_factory, tmdb_client, run_id, tranches=FOLLOWED_ONLY)

    assert result.seed_people == 1
    assert result.admitted == 1


# ── Credits snapshots: a dead sweep resumes (spec §4.4, NEU-2651) ─────────────


async def _seed_two_people(session):
    """Person 10 directs, person 11 is top-billed cast: both seeds of film 1."""
    film = await _seed_director(session)
    await add_credit(session, film, 11, credit_type="cast", department="Acting", credit_order=0)
    await session.commit()


async def _snapshots(session) -> dict[int, SweepCreditsSnapshot]:
    rows = await session.execute(
        select(SweepCreditsSnapshot).execution_options(populate_existing=True)
    )
    return {row.person_id: row for row in rows.scalars()}


async def _add_snapshot(
    session, person_id: int, *, age_hours: float, followed: bool = False, attachments=()
):
    session.add(
        SweepCreditsSnapshot(
            person_id=person_id,
            fetched_at=datetime.now(UTC) - timedelta(hours=age_hours),
            followed=followed,
            attachments=list(attachments),
        )
    )
    await session.commit()


@respx.mock
async def test_saves_a_snapshot_for_each_person_fetched_empty_ones_included(
    session, session_factory, tmdb_client, run_id
):
    await _seed_two_people(session)
    _mock_credits(10, crew=[make_credit_entry(100, department="Directing", job="Director")])
    _mock_credits(11)
    _mock_details(100)

    await _run(session_factory, tmdb_client, run_id)

    snapshots = await _snapshots(session)
    assert set(snapshots) == {10, 11}
    assert snapshots[10].attachments == [{"tmdb_id": 100, "title": "Movie 100", "role": "director"}]
    assert snapshots[11].attachments == [], "no undated credit is still an answer"
    assert snapshots[10].followed is False


@respx.mock
async def test_a_rerun_inside_the_window_asks_tmdb_for_nobody_and_reaches_the_same_tallies(
    session, session_factory, tmdb_client, run_id
):
    await _seed_two_people(session)
    director = _mock_credits(
        10, crew=[make_credit_entry(100, department="Directing", job="Director")]
    )
    cast = _mock_credits(11, cast=[make_credit_entry(100, order=0)])
    _mock_details(100)

    first = await _run(session_factory, tmdb_client, run_id)
    second = await _run(session_factory, tmdb_client, run_id)

    assert (director.call_count, cast.call_count) == (1, 1)
    assert second.people_reused == second.seed_people == 2
    assert first.people_reused == 0
    assert (second.candidates_found, second.withheld) == (first.candidates_found, first.withheld)
    assert second.attachment_histogram == first.attachment_histogram == Counter({2: 1})
    assert second.role_histogram == first.role_histogram


@respx.mock
async def test_a_stale_snapshot_is_refetched_and_replaced(
    session, session_factory, tmdb_client, run_id
):
    await _seed_director(session)
    await _add_snapshot(
        session,
        10,
        age_hours=REUSE_HOURS + 1,
        attachments=[{"tmdb_id": 999, "title": "Old", "role": "director"}],
    )
    route = _mock_credits(10, crew=[make_credit_entry(100, job="Director")])
    _mock_details(100)

    result = await _run(session_factory, tmdb_client, run_id)

    assert route.call_count == 1
    assert result.people_reused == 0
    snapshot = (await _snapshots(session))[10]
    assert [a["tmdb_id"] for a in snapshot.attachments] == [100]
    assert snapshot.fetched_at > datetime.now(UTC) - timedelta(minutes=5)


@respx.mock
async def test_a_snapshot_built_under_the_other_followed_flag_is_refetched(
    session, session_factory, tmdb_client, run_id
):
    """A followed person's non-seed credits attach as `followed` (D-50), so a snapshot built
    under the other flag holds the wrong attachments however fresh it is."""
    await _seed_director(session)
    await _add_snapshot(session, 10, age_hours=1, followed=True)
    route = _mock_credits(10)

    result = await _run(session_factory, tmdb_client, run_id)

    assert route.call_count == 1
    assert result.people_reused == 0
    assert (await _snapshots(session))[10].followed is False


@respx.mock
async def test_a_404_tombstones_the_person_and_deletes_their_snapshot(
    session, session_factory, tmdb_client, run_id
):
    await _seed_director(session)
    # Fresh, so only the 404 branch can remove it, not the prune; the flipped flag is what
    # makes the loop ask TMDB at all.
    await _add_snapshot(session, 10, age_hours=1, followed=True)
    respx.get(f"{BASE_URL}/person/10/movie_credits").mock(return_value=httpx.Response(404))

    result = await _run(session_factory, tmdb_client, run_id)

    assert result.person_missing == 1
    assert (await session.get(Person, 10, populate_existing=True)).tmdb_missing_at is not None
    assert await _snapshots(session) == {}


@respx.mock
async def test_a_zero_window_fetches_everyone_and_still_writes_snapshots(
    session, session_factory, tmdb_client, run_id
):
    await _seed_director(session)
    await session.commit()
    route = _mock_credits(10)

    await _run(session_factory, tmdb_client, run_id, reuse_hours=0)
    result = await _run(session_factory, tmdb_client, run_id, reuse_hours=0)

    assert route.call_count == 2
    assert result.people_reused == 0
    assert set(await _snapshots(session)) == {10}


@respx.mock
async def test_an_aborted_run_keeps_what_it_saved_and_prunes_nothing(
    session, session_factory, tmdb_client, run_id
):
    film = await _seed_director(session)
    for person_id in (11, 12, 13):
        await add_credit(
            session, film, person_id, credit_type="cast", department="Acting", credit_order=0
        )
    await session.commit()
    await _add_snapshot(session, 99, age_hours=REUSE_HOURS + 1)
    _mock_credits(10)
    for person_id in (11, 12, 13):
        respx.get(f"{BASE_URL}/person/{person_id}/movie_credits").mock(
            return_value=httpx.Response(500)
        )

    result = await _run(session_factory, tmdb_client, run_id, failure_threshold=3)

    assert result.aborted is True
    assert set(await _snapshots(session)) == {10, 99}, (
        "the person fetched before the abort is kept, and the stale row is not pruned"
    )


@respx.mock
async def test_a_completed_loop_prunes_stale_snapshots(
    session, session_factory, tmdb_client, run_id
):
    """What stops rows of people who have left the seed set from accumulating."""
    await _seed_director(session)
    # Past the one-day cycle `_run` walks on, and inside it.
    await _add_snapshot(session, 99, age_hours=24 * DAILY + 1)
    await _add_snapshot(session, 98, age_hours=1)
    _mock_credits(10)

    await _run(session_factory, tmdb_client, run_id)

    assert set(await _snapshots(session)) == {10, 98}


@respx.mock
async def test_a_reused_person_neither_resets_nor_advances_the_abort_guard(
    session, session_factory, tmdb_client, run_id
):
    """No request, so nothing for the guard to learn: an outage either side of a reused person
    is still one outage."""
    film = await _seed_director(session)
    for person_id in (11, 12):
        await add_credit(
            session, film, person_id, credit_type="cast", department="Acting", credit_order=0
        )
    await session.commit()
    await _add_snapshot(session, 11, age_hours=1)
    for person_id in (10, 12):
        respx.get(f"{BASE_URL}/person/{person_id}/movie_credits").mock(
            return_value=httpx.Response(500)
        )

    result = await _run(session_factory, tmdb_client, run_id, failure_threshold=2)

    assert result.aborted is True, "the reused person between the two failures reset nothing"
    assert (result.people_reused, result.person_failures) == (1, 2)


# --- the staggered weekly walk (NEU-2704) -------------------------------------------------


def _schedule(rewalk_days: int = WEEK) -> RewalkSchedule:
    return RewalkSchedule(
        now=datetime.now(UTC), today=TODAY, rewalk_days=rewalk_days, reuse_hours=REUSE_HOURS
    )


def _people(*, due: bool, count: int, start: int = 20) -> list[int]:
    """`count` person ids whose walk day is (or is not) `TODAY` in a weekly cycle."""
    schedule = _schedule()
    return [p for p in range(start, start + 50) if schedule.is_walk_day(p) == due][:count]


async def _seed_cast(session, person_ids, *, film_tmdb_id: int = 1):
    film = await add_film(session, film_tmdb_id, release_date=DATED)
    for person_id in person_ids:
        await add_credit(
            session, film, person_id, credit_type="cast", department="Acting", credit_order=0
        )
    await session.commit()


@respx.mock
async def test_the_weekly_walk_asks_only_the_people_due_and_the_people_without_a_snapshot(
    session, session_factory, tmdb_client, run_id
):
    due_today, not_due, stale, new = (
        _people(due=True, count=1)[0],
        *_people(due=False, count=2),
        _people(due=False, count=3)[2],
    )
    await _seed_cast(session, [due_today, not_due, stale, new])
    reused_attachment = {"tmdb_id": 300, "title": "Snapshot film", "role": "cast"}
    await _add_snapshot(session, due_today, age_hours=48)
    await _add_snapshot(session, not_due, age_hours=72, attachments=[reused_attachment])
    await _add_snapshot(session, stale, age_hours=24 * WEEK + 1)
    routes = {p: _mock_credits(p) for p in (due_today, not_due, stale, new)}
    _mock_details(300)

    result = await _run(session_factory, tmdb_client, run_id, rewalk_days=WEEK)

    assert {p: r.call_count for p, r in routes.items()} == {
        due_today: 1,
        not_due: 0,
        stale: 1,
        new: 1,
    }, "due today, past a whole cycle, and never asked are walked; the rest are read back"
    assert result.people_reused == 1
    assert result.candidates_found == 1, "a reused snapshot still reaches its candidates"


@respx.mock
@pytest.mark.parametrize(("reuse_hours", "asked"), [(REUSE_HOURS, 0), (0, 1)])
async def test_the_reuse_window_still_resumes_a_dead_run_for_the_people_due_today(
    session, session_factory, tmdb_client, run_id, reuse_hours, asked
):
    """A run that died after asking a person on their walk day: the rerun inside
    `SWEEP_ENUMERATE_REUSE_HOURS` reads them back, and `0` still turns resume off."""
    person_id = _people(due=True, count=1)[0]
    await _seed_cast(session, [person_id])
    await _add_snapshot(session, person_id, age_hours=1)
    route = _mock_credits(person_id)

    result = await _run(
        session_factory, tmdb_client, run_id, rewalk_days=WEEK, reuse_hours=reuse_hours
    )

    assert route.call_count == asked
    assert result.people_reused == 1 - asked


@respx.mock
async def test_the_weekly_walk_prunes_only_snapshots_older_than_the_cycle(
    session, session_factory, tmdb_client, run_id
):
    """A snapshot a few days old is still some person's answer until their walk day."""
    await _seed_director(session)
    await _add_snapshot(session, 99, age_hours=24 * WEEK + 1)
    await _add_snapshot(session, 98, age_hours=24 * 3)
    _mock_credits(10)

    await _run(session_factory, tmdb_client, run_id, rewalk_days=WEEK)

    assert set(await _snapshots(session)) == {10, 98}


# --- the export diff (NEU-2704) ------------------------------------------------------------

EXPORT = MovieExportSource(min_ids=1, timeout=1)
YESTERDAY = TODAY - timedelta(days=1)
# Ids present in both days' files, so a fixture's handful of changes stays inside the 95%
# floor the diff holds each file to.
STEADY = list(range(5000, 5100))


def _mock_exports(today_ids, yesterday_ids, *, video=(), today_body: bytes | None = None):
    respx.get(export_url(TODAY)).mock(
        return_value=httpx.Response(
            200, content=today_body or make_movie_export([*STEADY, *today_ids], video=video)
        )
    )
    respx.get(export_url(YESTERDAY)).mock(
        return_value=httpx.Response(200, content=make_movie_export([*STEADY, *yesterday_ids]))
    )


def _mock_new_film(tmdb_id: int, *, directed_by: int | None = None, **overrides):
    crew = (
        []
        if directed_by is None
        else [{"id": directed_by, "name": "D", "credit_id": f"d{tmdb_id}", "job": "Director"}]
    )
    return respx.get(f"{BASE_URL}/movie/{tmdb_id}").mock(
        return_value=httpx.Response(
            200,
            json=make_details(
                tmdb_id,
                release_date="",
                status="Planned",
                credits={"cast": [], "crew": crew},
                **overrides,
            ),
        )
    )


@respx.mock
async def test_the_diff_admits_a_new_film_its_credits_tie_to_an_enumerated_person(
    session, session_factory, tmdb_client, run_id
):
    await _seed_director(session)
    await session.commit()
    _mock_credits(10)
    _mock_exports(today_ids=[1, 700, 701, 702], yesterday_ids=[1], video=[702])
    admitted = _mock_new_film(700, directed_by=10)
    unreached = _mock_new_film(701, directed_by=999)
    video = respx.get(f"{BASE_URL}/movie/702").mock(return_value=httpx.Response(500))

    result = await _run(
        session_factory, tmdb_client, run_id, tranches=DIRECTORS_ONLY, export_source=EXPORT
    )

    assert result.export is not None
    assert (result.export.day, result.export.ids_read) == (TODAY, len(STEADY) + 4)
    assert (result.export.new, result.export.video) == (3, 1)
    assert (result.export.fetched, result.export.reached, result.export.admitted) == (2, 1, 1)
    assert (admitted.call_count, unreached.call_count, video.call_count) == (1, 1, 0)
    assert result.admitted == 1
    film = (await session.execute(select(Film).where(Film.tmdb_id == 700))).scalar_one()
    assert film.title == "Movie 700"
    assert (await _run_row(session, run_id)).items_processed == 1


@respx.mock
async def test_a_new_film_the_walk_already_reached_is_fetched_once(
    session, session_factory, tmdb_client, run_id
):
    await _seed_director(session)
    await session.commit()
    _mock_credits(10, crew=[make_credit_entry(700, job="Director")])
    _mock_exports(today_ids=[700], yesterday_ids=[])
    route = _mock_new_film(700, directed_by=10)

    result = await _run(
        session_factory, tmdb_client, run_id, tranches=DIRECTORS_ONLY, export_source=EXPORT
    )

    assert route.call_count == 1, "the walk's judge loop fetches it; the diff does not"
    assert result.export is not None
    assert (result.export.new, result.export.fetched) == (1, 0)
    assert result.admitted == 1


def _mock_credited_film(tmdb_id: int, *, director: int | None, cast: int | None, **overrides):
    crew = [] if director is None else [{"id": director, "name": "D", "job": "Director"}]
    cast_list = [] if cast is None else [{"id": cast, "name": "C", "order": 0}]
    for i, entry in enumerate([*crew, *cast_list]):
        entry["credit_id"] = f"c{tmdb_id}-{i}"
    respx.get(f"{BASE_URL}/movie/{tmdb_id}").mock(
        return_value=httpx.Response(
            200,
            json=make_details(
                tmdb_id,
                **{
                    "release_date": "",
                    "status": "Planned",
                    "credits": {"cast": cast_list, "crew": crew},
                    **overrides,
                },
            ),
        )
    )


@respx.mock
async def test_the_diff_reports_its_own_skips_by_reason_beside_the_enumerate_wide_ones(
    session, session_factory, tmdb_client, run_id
):
    """NEU-2964: the enumerate clause's skips sum the walk's candidates and the diff's, so the
    export clause names the diff's alone, and counts the fetched films no seed is credited on.
    Here the walk and the diff each lose a film to `dated`, and the enumerate-wide count is
    both of them."""
    film = await _seed_director(session)
    await add_credit(session, film, 20, credit_type="cast", department="Acting", credit_order=0)
    await session.commit()
    _mock_credits(10, crew=[make_credit_entry(800, job="Director")])
    _mock_credits(20)
    _mock_credited_film(800, director=10, cast=None, release_date="2026-11-08")
    # Yesterday's file padded with ids that left it, none in the catalog, so seven new ones
    # stay inside the 95% floor.
    _mock_exports(today_ids=[1, *range(700, 707)], yesterday_ids=[1, 900, 901, 902])
    _mock_credited_film(700, director=10, cast=20)
    _mock_credited_film(701, director=10, cast=None)
    _mock_credited_film(702, director=10, cast=None, release_date="2026-11-08")
    _mock_credited_film(703, director=10, cast=None, status="Released")
    _mock_credited_film(704, director=None, cast=20)
    _mock_credited_film(705, director=999, cast=None)
    respx.get(f"{BASE_URL}/movie/706").mock(return_value=httpx.Response(404))

    result = await _run(
        session_factory,
        tmdb_client,
        run_id,
        tranches=DIRECTORS_ONLY,
        corroboration_threshold=2,
        export_source=EXPORT,
    )

    exported = result.export
    assert exported is not None
    assert (exported.fetched, exported.reached, exported.admitted) == (7, 5, 1)
    assert exported.skip_counts == Counter(dated=1, status=1, corroboration=1, no_tranche=1)
    assert exported.unreached == 1
    assert sum(exported.skip_counts.values()) + exported.admitted == exported.reached
    assert result.skip_counts == Counter(dated=2, status=1, corroboration=1, no_tranche=1)
    parts = sweep_detail(
        result,
        RefreshResult(),
        FieldEventResult(),
        CreditEventResult(),
        CreditDetachmentResult(),
        ReleaseEventResult(),
        CompanyEventResult(),
        CollectionEventResult(),
        ConfirmEventResult(),
    ).split("; ")
    assert parts[0] == (
        "enumerate: 2 seeds (0 missing), 6 candidates, 1 admitted, "
        "skipped 5 (corroboration=1, dated=2, no_tranche=1, status=1), 0 failed"
    )
    assert parts[1] == (
        f"export {TODAY}: {len(STEADY) + 8} ids, 7 new (0 video), 7 fetched, 5 reached, "
        "1 admitted (corroboration=1, dated=1, no_tranche=1, status=1), 1 unreached, "
        "0 left the export (0 missing)"
    )


@respx.mock
async def test_a_catalog_film_that_left_the_export_is_tombstoned_only_on_a_404(
    session, session_factory, tmdb_client, run_id
):
    await _seed_director(session)
    await add_film(session, 2, release_date=DATED)
    await session.commit()
    _mock_credits(10)
    _mock_exports(today_ids=[], yesterday_ids=[1, 2])
    gone = respx.get(f"{BASE_URL}/movie/1").mock(return_value=httpx.Response(404))
    still_there = _mock_new_film(2)

    result = await _run(session_factory, tmdb_client, run_id, export_source=EXPORT)

    assert result.export is not None
    assert (result.export.left_export, result.export.missing) == (2, 1)
    assert (gone.call_count, still_there.call_count) == (1, 1)
    films = {
        f.tmdb_id: f
        for f in (
            await session.execute(select(Film).execution_options(populate_existing=True))
        ).scalars()
    }
    assert films[1].tmdb_missing_at is not None
    assert films[2].tmdb_missing_at is None, "a disappearance is a hint; only a 404 is missing"


async def _a_failed_diff_writes_nothing(session, session_factory, tmdb_client, run_id, **mocks):
    """The shared body of the two failure tests below: film 1 has left today's export, so a
    diff that trusted the file would ask about it and tombstone it on the 404."""
    await _seed_director(session)
    await session.commit()
    _mock_credits(10, crew=[make_credit_entry(100, job="Director")])
    walked = _mock_details(100)
    _mock_exports(today_ids=[], yesterday_ids=[1], **mocks)
    gone = respx.get(f"{BASE_URL}/movie/1").mock(return_value=httpx.Response(404))

    result = await _run(
        session_factory,
        tmdb_client,
        run_id,
        tranches=DIRECTORS_ONLY,
        export_source=MovieExportSource(min_ids=len(STEADY), timeout=1),
    )

    assert result.export is not None and result.export.error
    assert (result.export.left_export, result.export.missing) == (0, 0)
    assert gone.call_count == 0
    film = (
        await session.execute(
            select(Film).where(Film.tmdb_id == 1).execution_options(populate_existing=True)
        )
    ).scalar_one()
    assert film.tmdb_missing_at is None
    assert walked.call_count == 1 and result.admitted == 1, "the walk's candidates still run"
    return result


@respx.mock
async def test_a_truncated_export_fails_the_diff_and_tombstones_nothing(
    session, session_factory, tmdb_client, run_id
):
    whole = make_movie_export(STEADY)

    result = await _a_failed_diff_writes_nothing(
        session, session_factory, tmdb_client, run_id, today_body=whole[: len(whole) // 2]
    )

    assert result.export is not None
    assert "did not decompress cleanly" in (result.export.error or "")


@respx.mock
async def test_an_implausibly_small_export_fails_the_diff_and_tombstones_nothing(
    session, session_factory, tmdb_client, run_id
):
    result = await _a_failed_diff_writes_nothing(
        session, session_factory, tmdb_client, run_id, today_body=make_movie_export(STEADY[:10])
    )

    assert result.export is not None
    assert "under the floor" in (result.export.error or "")


@respx.mock
async def test_a_walked_candidates_own_credits_count_people_whose_snapshot_predates_it(
    session, session_factory, tmdb_client, run_id
):
    """Under the weekly walk a person off their walk day is read from a snapshot that cannot
    name a film created since. The candidate's own credits, in the same fetch, still count
    them: here the director is what admits the film, and the tally is two people."""
    walked, read_back = _people(due=True, count=1)[0], _people(due=False, count=1)[0]
    await _seed_cast(session, [walked, read_back])
    await _add_snapshot(session, read_back, age_hours=72)
    _mock_credits(walked, cast=[make_credit_entry(700, order=0)])
    respx.get(f"{BASE_URL}/movie/700").mock(
        return_value=httpx.Response(
            200,
            json=make_details(
                700,
                release_date="",
                status="Planned",
                credits={
                    "cast": [{"id": walked, "name": "C", "credit_id": "c700", "order": 0}],
                    "crew": [
                        {"id": read_back, "name": "D", "credit_id": "d700", "job": "Director"}
                    ],
                },
            ),
        )
    )

    result = await _run(
        session_factory, tmdb_client, run_id, rewalk_days=WEEK, tranches=DIRECTORS_ONLY
    )

    assert result.people_reused == 1
    assert result.admitted == 1
    assert result.attachment_histogram == Counter({2: 1})
    assert result.role_histogram == Counter({"cast": 1, "director": 1})
