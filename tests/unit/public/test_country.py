import pytest

from upmovies.public.country import COUNTRY_DISPLAY_NAMES, country_display_name, country_place_name


def test_mapped_code_uses_the_curated_display_name():
    assert country_display_name("US", "United States of America") == "USA"
    assert country_display_name("GB", "United Kingdom") == "UK"


def test_unmapped_code_falls_through_to_the_catalog_name():
    assert country_display_name("FR", "France") == "France"


def test_code_with_no_catalog_row_falls_through_to_the_raw_code():
    # A missing `catalog.production_country` row is a catalog gap, not a reason to drop a
    # co-production partner from the parenthetical.
    assert country_display_name("ZZ", None) == "ZZ"


def test_mapped_code_wins_even_when_the_catalog_row_is_missing():
    assert country_display_name("US", None) == "USA"


def test_map_is_keyed_by_uppercase_alpha_2_codes():
    assert all(len(code) == 2 and code.isupper() for code in COUNTRY_DISPLAY_NAMES)


@pytest.mark.parametrize(
    ("code", "catalog_name", "expected"),
    [
        ("US", "United States of America", "the US"),
        ("GB", "United Kingdom", "the UK"),
        ("NL", "Netherlands", "the Netherlands"),
        ("JP", "Japan", "Japan"),
        ("BA", "Bosnia and Herzegovina", "Bosnia"),
        ("XX", None, "XX"),
    ],
)
def test_country_place_name_reads_in_a_sentence(code, catalog_name, expected):
    """NEU-3064's opens line: "Opens Dec 25, 2026 in the UK". The prose names are their own
    map, so a title parenthetical still reads "USA" and "UK"."""
    assert country_place_name(code, catalog_name) == expected
