"""TMDB's daily movie export: reading one file, refusing a bad one, and diffing two days
(NEU-2704)."""

import gzip
from datetime import date

import httpx
import pytest
import respx

from tests.fixtures.tmdb import make_movie_export
from upmovies.ingest.tmdb.export import (
    EXPORT_BASE_URL,
    ExportIds,
    ExportUnavailableError,
    MovieExportSource,
    TruncatedExportError,
    export_is_implausible,
    export_url,
    parse_movie_export,
)

TODAY = date(2026, 12, 1)
YESTERDAY = date(2026, 11, 30)
DAY_BEFORE = date(2026, 11, 29)
# Enough ids under every fixture that a handful of new ones stays inside the 95% floor.
BASE = list(range(1000, 1100))


def _export(day: date, ids, **kwargs) -> ExportIds:
    return parse_movie_export(make_movie_export(ids, **kwargs), day=day)


def _mock_file(day: date, body: bytes | None, *, status: int = 200):
    return respx.get(export_url(day)).mock(return_value=httpx.Response(status, content=body or b""))


def test_the_url_is_tmdbs_zero_padded_month_day_year():
    assert export_url(date(2026, 3, 4)) == f"{EXPORT_BASE_URL}/movie_ids_03_04_2026.json.gz"


def test_parses_every_id_and_which_are_videos():
    export = _export(TODAY, [3, 1, 2], video=[2])

    assert export.count == 3
    assert export.ids() == [1, 2, 3]
    assert (export.is_video(2), export.is_video(1)) == (True, False)
    assert 4 not in export


def test_a_malformed_line_is_skipped_and_the_rest_survive():
    raw = gzip.compress(b'{"id": 1}\nnot json\n{"id": "2"}\n{"id": true}\n{"id": 3}\n')

    assert parse_movie_export(raw, day=TODAY).ids() == [1, 3]


def test_a_truncated_file_raises_rather_than_parsing_short():
    """A file cut short would read as every later id gone."""
    raw = make_movie_export(range(1, 2000))

    with pytest.raises(TruncatedExportError):
        parse_movie_export(raw[: len(raw) // 2], day=TODAY)


def test_a_file_with_no_ids_raises():
    with pytest.raises(ValueError, match="zero ids"):
        parse_movie_export(gzip.compress(b"\n"), day=TODAY)


def test_a_file_under_the_absolute_floor_is_implausible():
    current, previous = _export(TODAY, range(1, 10)), _export(YESTERDAY, range(1, 10))

    assert "under the floor of 20" in (export_is_implausible(current, previous, min_ids=20) or "")
    assert export_is_implausible(current, previous, min_ids=5) is None


@pytest.mark.parametrize(
    ("current_size", "previous_size"),
    [(90, 100), (100, 90)],
    ids=["current short: phantom disappearances", "previous short: phantom new ids"],
)
def test_either_file_under_95_percent_of_the_other_is_implausible(current_size, previous_size):
    current = _export(TODAY, range(1, current_size + 1))
    previous = _export(YESTERDAY, range(1, previous_size + 1))

    assert "under 95%" in (export_is_implausible(current, previous, min_ids=1) or "")


@respx.mock
async def test_the_diff_is_todays_ids_not_in_yesterdays():
    _mock_file(TODAY, make_movie_export([*BASE, 1, 2, 4, 5], video=[5]))
    _mock_file(YESTERDAY, make_movie_export([*BASE, 1, 2, 3]))

    diff = await MovieExportSource(min_ids=1, timeout=1).diff(today=TODAY)

    assert diff.current.day == TODAY
    assert diff.new_ids == [4, 5], "a video entry is new too; the caller skips it"
    assert diff.disappeared({1, 3, 9}) == [3], "only ids the previous file held can leave"


@respx.mock
async def test_walks_back_a_day_when_todays_file_is_not_published():
    _mock_file(TODAY, None, status=403)
    _mock_file(YESTERDAY, make_movie_export([*BASE, 1, 2, 3]))
    _mock_file(DAY_BEFORE, make_movie_export([*BASE, 1, 2]))

    diff = await MovieExportSource(min_ids=1, timeout=1).diff(today=TODAY)

    assert (diff.current.day, diff.previous.day) == (YESTERDAY, DAY_BEFORE)
    assert diff.new_ids == [3]


@respx.mock
async def test_no_file_inside_the_lookback_raises():
    for day in (TODAY, YESTERDAY, DAY_BEFORE):
        _mock_file(day, None, status=404)

    with pytest.raises(ExportUnavailableError):
        await MovieExportSource(min_ids=1, timeout=1).diff(today=TODAY)


@respx.mock
async def test_a_server_error_is_not_read_as_unpublished():
    _mock_file(TODAY, None, status=503)

    with pytest.raises(httpx.HTTPStatusError):
        await MovieExportSource(min_ids=1, timeout=1).diff(today=TODAY)


@respx.mock
async def test_a_diff_past_the_new_id_ceiling_is_refused():
    """Each new id is a request from the shared budget, so a runaway diff is not spent."""
    _mock_file(TODAY, make_movie_export(range(1, 21)))
    _mock_file(YESTERDAY, make_movie_export(range(1, 20)))

    with pytest.raises(ValueError, match="over the ceiling"):
        await MovieExportSource(min_ids=1, max_new_ids=0, timeout=1).diff(today=TODAY)


@respx.mock
async def test_an_implausible_pair_is_refused():
    _mock_file(TODAY, make_movie_export(range(1, 50)))
    _mock_file(YESTERDAY, make_movie_export(range(1, 100)))

    with pytest.raises(ValueError, match="under 95%"):
        await MovieExportSource(min_ids=1, timeout=1).diff(today=TODAY)
