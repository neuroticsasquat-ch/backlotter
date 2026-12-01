"""The seed-grade role rules, which decide both who is a seed person and which of their
credits can admit a film. Moved here from the probe (NEU-1073) now that the sweep owns
them — one definition of seed grade, or the probe measures a different sweep than the one
that runs.
"""

import pytest

from tests.fixtures.tmdb import make_credit_entry, make_details, make_person_movie_credits
from upmovies.ingest.sweep import seed_attachments, tally_attachments
from upmovies.ingest.sweep.seeds import film_attachments
from upmovies.ingest.tmdb.schemas import TMDBMovieDetails, TMDBPersonMovieCredits


def _credits(person_id: int, **kwargs) -> TMDBPersonMovieCredits:
    return TMDBPersonMovieCredits.model_validate(make_person_movie_credits(person_id, **kwargs))


def test_seed_attachments_keeps_director_writer_and_top_five_cast():
    credits = _credits(
        7,
        cast=[make_credit_entry(100, order=4)],
        crew=[
            make_credit_entry(101, department="Directing", job="Director"),
            make_credit_entry(102, department="Writing", job="Writer"),
            make_credit_entry(103, department="Writing", job="Screenplay"),
        ],
    )

    assert {(a.tmdb_id, a.role) for a in seed_attachments(7, credits)} == {
        (100, "cast"),
        (101, "director"),
        (102, "writer"),
        (103, "writer"),
    }


@pytest.mark.parametrize(
    "entry",
    [
        {"order": 5},  # billed outside the top five
        {"order": None},  # unbilled
    ],
)
def test_seed_attachments_drops_cast_below_the_top_five(entry):
    credits = _credits(7, cast=[make_credit_entry(100, **entry)])

    assert seed_attachments(7, credits) == []


@pytest.mark.parametrize("job", ["Thanks", "Producer", "Executive Producer", "Original Music"])
def test_seed_attachments_drops_non_seed_grade_crew_jobs(job):
    """The role is judged on the candidate film, so a "Special Thanks" credit cannot drag
    in someone's short film on the strength of the directing credit that made them a seed."""
    credits = _credits(7, crew=[make_credit_entry(100, department="Crew", job=job)])

    assert seed_attachments(7, credits) == []


def test_seed_attachments_drops_dated_films():
    credits = _credits(
        7,
        crew=[
            make_credit_entry(100, job="Director", release_date="2027-05-01"),
            make_credit_entry(101, job="Director"),
        ],
    )

    assert [a.tmdb_id for a in seed_attachments(7, credits)] == [101]


def test_seed_attachments_carries_the_seed_person():
    credits = _credits(7, crew=[make_credit_entry(100, job="Director")])

    assert [a.person_id for a in seed_attachments(7, credits)] == [7]


def test_tally_counts_distinct_people_not_credits():
    # One person credited as both director and writer is a single attachment.
    attachments = [
        *seed_attachments(
            7,
            _credits(
                7,
                crew=[
                    make_credit_entry(100, job="Director"),
                    make_credit_entry(100, job="Writer"),
                ],
            ),
        ),
        *seed_attachments(8, _credits(8, cast=[make_credit_entry(100, order=1)])),
    ]

    tally = tally_attachments(attachments)[100]
    assert tally.seed_attachment_count == 2
    assert tally.roles == {"director", "writer", "cast"}


def test_tally_groups_by_film():
    attachments = [
        *seed_attachments(7, _credits(7, crew=[make_credit_entry(100, job="Director")])),
        *seed_attachments(8, _credits(8, crew=[make_credit_entry(101, job="Director")])),
    ]

    tallies = tally_attachments(attachments)
    assert sorted(tallies) == [100, 101]
    assert all(t.seed_attachment_count == 1 for t in tallies.values())


# --- the followed half (D-50) ---------------------------------------------------------------


def test_a_followed_person_reaches_their_non_seed_credits_too():
    """Their seed-grade credits keep their own roles; only the rest are `followed`, so the
    tranches judge the two kinds of candidate separately."""
    credits = _credits(
        7,
        cast=[make_credit_entry(100, order=0), make_credit_entry(101, order=11)],
        crew=[
            make_credit_entry(102, department="Directing", job="Director"),
            make_credit_entry(103, department="Camera", job="Cinematographer"),
        ],
    )

    assert {(a.tmdb_id, a.role) for a in seed_attachments(7, credits, followed=True)} == {
        (100, "cast"),
        (101, "followed"),
        (102, "director"),
        (103, "followed"),
    }


def test_a_person_nobody_follows_that_widely_reaches_seed_grade_only():
    """The default, and the whole of the pre-M9 behaviour: `followed=False` is what the probe
    passes, so it keeps measuring seed grade alone."""
    credits = _credits(
        7,
        cast=[make_credit_entry(101, order=11)],
        crew=[make_credit_entry(103, department="Camera", job="Cinematographer")],
    )

    assert seed_attachments(7, credits) == []


def test_a_followed_person_still_reaches_no_dated_film():
    """`followed` widens which *credits* count, never which films: a dated entry belongs to
    discover, not to the sweep, at every role."""
    credits = _credits(
        7,
        cast=[make_credit_entry(100, order=11, release_date="2027-05-01")],
        crew=[make_credit_entry(101, department="Crew", job="Gaffer", release_date="2027-05-01")],
    )

    assert seed_attachments(7, credits, followed=True) == []


# --- a film's own credits, for the export diff (NEU-2704) -------------------------------


def _film(cast=(), crew=()) -> TMDBMovieDetails:
    return TMDBMovieDetails.model_validate(
        make_details(
            500,
            release_date="",
            credits={
                "cast": [
                    {"id": pid, "name": f"P{pid}", "credit_id": f"c{pid}", "order": order}
                    for pid, order in cast
                ],
                "crew": [
                    {"id": pid, "name": f"P{pid}", "credit_id": f"w{pid}", "job": job}
                    for pid, job in crew
                ],
            },
        )
    )


def test_film_attachments_reach_enumerated_people_at_their_role_on_this_film():
    film = _film(cast=[(1, 0), (2, 7), (3, 0)], crew=[(4, "Director"), (5, "Screenplay")])

    found = film_attachments(film, enumerated={1, 2, 4, 5}, followed=set())

    assert {(a.person_id, a.role) for a in found} == {(1, "cast"), (4, "director"), (5, "writer")}
    assert {a.tmdb_id for a in found} == {500}


def test_film_attachments_give_a_followed_person_their_non_seed_credits():
    film = _film(cast=[(2, 7)], crew=[(6, "Editor"), (7, "Editor")])

    found = film_attachments(film, enumerated={2, 6, 7}, followed={2, 6})

    assert {(a.person_id, a.role) for a in found} == {(2, "followed"), (6, "followed")}


def test_film_attachments_match_the_walk_so_both_paths_tally_alike():
    """Person 1 directs film 500: the walk reads it off their filmography, the diff off the
    film's credits, and the tally the judge sees is the same."""
    walked = seed_attachments(
        1,
        TMDBPersonMovieCredits.model_validate(
            make_person_movie_credits(1, crew=[make_credit_entry(500, job="Director")])
        ),
    )
    diffed = film_attachments(_film(crew=[(1, "Director")]), enumerated={1}, followed=set())

    walk_tally, diff_tally = tally_attachments(walked)[500], tally_attachments(diffed)[500]
    assert (walk_tally.seed_person_ids, walk_tally.roles) == (
        diff_tally.seed_person_ids,
        diff_tally.roles,
    )


def test_a_film_with_no_credits_block_reaches_nobody():
    film = TMDBMovieDetails.model_validate(make_details(500))

    assert film_attachments(film, enumerated={1}, followed={1}) == []
