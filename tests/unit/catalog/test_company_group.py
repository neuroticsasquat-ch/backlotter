"""NEU-3076 D-1 and D-2: which companies are one group, and what a swap leaves once same-group
changes cancel out."""

import csv
from functools import cache
from pathlib import Path

import pytest

from upmovies.catalog.company_group import (
    KNOWN_GROUPS,
    Company,
    cancel_same_group,
    company_name_key,
    same_company_group,
)

_KNOWN_SWAPS = Path(__file__).parents[2] / "fixtures" / "known_company_swaps.csv"
"""A copy of `docs/specs/NEU-3076-known-swaps.csv`: every observation from 2026-09-24 to
2026-12-14 that published both a joining and a leaving card for one film, with the outcome
the spec gives it. A copy, because the spec is documentation and may move."""


def _companies(cell: str) -> list[Company]:
    companies: list[Company] = []
    for part in cell.split("; "):
        company_id, name = part.split(":", 1)
        companies.append((int(company_id), name))
    return companies


@cache
def _known_swaps() -> tuple[dict[str, str], ...]:
    with _KNOWN_SWAPS.open(newline="") as f:
        return tuple(csv.DictReader(f))


def _outcome(arrived: list[Company], left: list[Company]) -> str:
    arrived, left = cancel_same_group(arrived, left)
    if arrived and left:
        return "replaced"
    if arrived:
        return "attached"
    if left:
        return "removed"
    return "none"


def test_the_rule_gives_each_known_swap_its_outcome():
    wrong = [
        (row["film"], row["lost"], row["gained"], row["outcome"], got)
        for row in _known_swaps()
        if (got := _outcome(_companies(row["gained"]), _companies(row["lost"]))) != row["outcome"]
    ]

    assert wrong == []


def test_the_known_swaps_add_up_to_the_spec_totals():
    totals: dict[str, int] = {}
    for row in _known_swaps():
        totals[row["outcome"]] = totals.get(row["outcome"], 0) + 1

    assert totals == {"none": 93, "replaced": 64, "attached": 8, "removed": 2}


def test_universal_pictures_and_universal_music_group_are_two_groups():
    assert not same_company_group((33, "Universal Pictures"), (900003, "Universal Music Group"))


def test_names_differing_only_by_filler_words_are_one_group():
    assert same_company_group((900001, "Sky"), (900002, "Sky Cinema"))
    assert same_company_group((900001, "Léa Films"), (900002, "LEA Productions Ltd."))


def test_two_names_made_only_of_filler_words_are_compared_whole():
    assert company_name_key("The Film Company") == ("the", "film", "company")
    assert not same_company_group((900001, "Film Company"), (900002, "The Film Company"))
    assert not same_company_group((900001, "Film Company"), (900002, "Sky"))


def test_a_known_group_matches_by_id_whatever_the_names():
    assert same_company_group((34, "Sony Pictures"), (5, "Columbia Pictures"))
    assert not same_company_group((34, "Sony Pictures"), (33, "Universal Pictures"))


def test_no_company_is_in_two_known_groups():
    seen: dict[int, str] = {}
    duplicated = []
    for name, company_ids in KNOWN_GROUPS:
        for company_id in company_ids:
            if company_id in seen:
                duplicated.append((company_id, seen[company_id], name))
            seen[company_id] = name

    assert duplicated == []


@pytest.mark.parametrize(
    ("arrived", "left", "kept"),
    [
        # Not one for one: two leaving for one arriving, all one group, is nothing.
        (
            [(314016, "Blumhouse Atomic")],
            [(76907, "Atomic Monster"), (3172, "Blumhouse Productions")],
            ([], []),
        ),
        # A same-group pair beside an unrelated arrival leaves the arrival alone.
        (
            [(5, "Columbia Pictures"), (900004, "Plan B")],
            [(34, "Sony Pictures")],
            ([(900004, "Plan B")], []),
        ),
    ],
)
def test_same_group_changes_cancel_out(
    arrived: list[Company], left: list[Company], kept: tuple[list[Company], list[Company]]
):
    assert cancel_same_group(arrived, left) == kept
