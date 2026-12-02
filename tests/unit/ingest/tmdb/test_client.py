import ast
import json
import logging
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import respx

from tests.fixtures.tmdb import (
    make_credit_entry,
    make_details,
    make_person_movie_credits,
    make_person_search_hit,
    make_person_search_page,
    make_release_dates,
    make_video,
    make_videos,
    make_watch_providers,
)
from upmovies.config import Settings
from upmovies.ingest.tmdb import client as tmdb_client_module
from upmovies.ingest.tmdb.client import (
    RETRY_BACKOFF_CAP_SECONDS,
    TMDBAuthRejected,
    TMDBClient,
    TMDBNotFound,
)
from upmovies.ingest.tmdb.schemas import (
    TMDBCredits,
    TMDBDiscoverResponse,
    TMDBMovieDetails,
    TMDBPersonMovieCredits,
)

BASE_URL = "https://api.themoviedb.org/3"


def _client(retry_max_attempts: int = 3) -> TMDBClient:
    return TMDBClient(
        base_url=BASE_URL,
        retry_max_attempts=retry_max_attempts,
        retry_base_delay=0.01,
    )


@respx.mock
async def test_discover_movies_parses_response_and_sends_the_page_and_no_api_key():
    route = respx.get(f"{BASE_URL}/discover/movie").mock(
        return_value=httpx.Response(
            200,
            json={
                "page": 1,
                "total_pages": 3,
                "total_results": 60,
                "results": [{"id": 1, "title": "One"}, {"id": 2, "title": "Two"}],
            },
        )
    )
    async with _client() as c:
        result = await c.discover_movies(page=1, sort_by="popularity.desc")

    assert isinstance(result, TMDBDiscoverResponse)
    assert result.total_pages == 3
    assert [m.id for m in result.results] == [1, 2]
    params = route.calls.last.request.url.params
    # No credential of our own: tmdb-proxy adds the one TMDB credential (NEU-2701).
    assert "api_key" not in params
    assert params.get("page") == "1"
    assert params.get("sort_by") == "popularity.desc"


@respx.mock
async def test_discover_movies_paginates():
    respx.get(f"{BASE_URL}/discover/movie", params={"page": "2"}).mock(
        return_value=httpx.Response(
            200,
            json={
                "page": 2,
                "total_pages": 3,
                "total_results": 60,
                "results": [{"id": 3, "title": "Three"}],
            },
        )
    )
    async with _client() as c:
        result = await c.discover_movies(page=2)
    assert result.page == 2
    assert result.results[0].id == 3


@respx.mock
async def test_movie_details_parses_status_and_imdb_id():
    respx.get(f"{BASE_URL}/movie/27205").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": 27205,
                "title": "Inception",
                "status": "Released",
                "imdb_id": "tt1375666",
                "release_date": "2010-07-15",
            },
        )
    )
    async with _client() as c:
        details = await c.movie_details(27205)
    assert isinstance(details, TMDBMovieDetails)
    assert details.status == "Released"
    assert details.imdb_id == "tt1375666"


@respx.mock
async def test_client_retries_on_5xx_then_succeeds():
    route = respx.get(f"{BASE_URL}/movie/42").mock(
        side_effect=[
            httpx.Response(503),
            httpx.Response(503),
            httpx.Response(200, json={"id": 42, "title": "ok"}),
        ]
    )
    async with _client() as c:
        details = await c.movie_details(42)
    assert details.id == 42
    assert route.call_count == 3


@respx.mock
async def test_client_honors_retry_after_on_429():
    route = respx.get(f"{BASE_URL}/movie/7").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "0"}),
            httpx.Response(200, json={"id": 7, "title": "ok"}),
        ]
    )
    async with _client() as c:
        details = await c.movie_details(7)
    assert details.id == 7
    assert route.call_count == 2


@respx.mock
async def test_client_raises_after_exhausting_retries_on_5xx():
    respx.get(f"{BASE_URL}/movie/500").mock(return_value=httpx.Response(503))
    async with _client(retry_max_attempts=2) as c:
        with pytest.raises(httpx.HTTPStatusError):
            await c.movie_details(500)


@respx.mock
async def test_client_does_not_retry_on_404():
    route = respx.get(f"{BASE_URL}/movie/9999").mock(return_value=httpx.Response(404))
    async with _client() as c:
        with pytest.raises(httpx.HTTPStatusError):
            await c.movie_details(9999)
    assert route.call_count == 1


# --- the bounded 429 retry (NEU-2701) ---------------------------------------------------------


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Every wait the client asks for, recorded instead of slept, so a 30 s cap is asserted
    without spending 30 s."""
    recorded: list[float] = []

    async def fake_sleep(delay: float) -> None:
        recorded.append(delay)

    # The client module's own `asyncio` name, not the `asyncio` module: the event loop and
    # everything else in the process keep the real `sleep`.
    monkeypatch.setattr(tmdb_client_module, "asyncio", SimpleNamespace(sleep=fake_sleep))
    return recorded


def _paced_client(retry_max_attempts: int) -> TMDBClient:
    """The production base delay, 0.5 s, so the backoff reads as the spec writes it."""
    return TMDBClient(
        base_url=BASE_URL, retry_max_attempts=retry_max_attempts, retry_base_delay=0.5
    )


PROXY_429_BODY = {
    "status_code": 25,
    "status_message": "tmdb-proxy: budget exhausted",
    "proxy": True,
}


@respx.mock
async def test_a_numeric_retry_after_is_waited_out(sleeps: list[float]):
    respx.get(f"{BASE_URL}/movie/7").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "3"}, json=PROXY_429_BODY),
            httpx.Response(200, json={"id": 7, "title": "ok"}),
        ]
    )
    async with _paced_client(retry_max_attempts=5) as c:
        assert (await c.movie_details(7)).id == 7
    assert sleeps == [3]


@respx.mock
async def test_an_unreadable_retry_after_backs_off_rather_than_raising(sleeps: list[float]):
    """Before NEU-2701 `float("abc")` raised `ValueError` out of the retry loop."""
    route = respx.get(f"{BASE_URL}/movie/7").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "abc"}),
            httpx.Response(429, headers={"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}),
            httpx.Response(200, json={"id": 7, "title": "ok"}),
        ]
    )
    async with _paced_client(retry_max_attempts=5) as c:
        assert (await c.movie_details(7)).id == 7
    assert route.call_count == 3
    assert sleeps == [0.5, 1.0]


@respx.mock
async def test_header_less_429s_back_off_exponentially_to_a_30_second_cap(sleeps: list[float]):
    respx.get(f"{BASE_URL}/movie/7").mock(
        side_effect=[httpx.Response(429)] * 8 + [httpx.Response(200, json={"id": 7, "title": "ok"})]
    )
    async with _paced_client(retry_max_attempts=9) as c:
        assert (await c.movie_details(7)).id == 7
    assert sleeps == [0.5, 1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0]
    assert max(sleeps) == RETRY_BACKOFF_CAP_SECONDS


@respx.mock
async def test_429s_stop_after_max_attempts_and_raise(sleeps: list[float]):
    """Before NEU-2701 a 429 did not count against the retry budget, so a header-less one
    retried every 0.5 s forever."""
    route = respx.get(f"{BASE_URL}/movie/7").mock(
        return_value=httpx.Response(429, json=PROXY_429_BODY)
    )
    async with _paced_client(retry_max_attempts=3) as c:
        with pytest.raises(httpx.HTTPStatusError) as excinfo:
            await c.movie_details(7)
    assert excinfo.value.response.status_code == 429
    assert route.call_count == 3
    assert sleeps == [0.5, 1.0]


@respx.mock
async def test_429s_and_server_errors_share_one_retry_budget(sleeps: list[float]):
    route = respx.get(f"{BASE_URL}/movie/7").mock(
        side_effect=[httpx.Response(503), httpx.Response(429), httpx.Response(503)]
    )
    async with _paced_client(retry_max_attempts=3) as c:
        with pytest.raises(httpx.HTTPStatusError):
            await c.movie_details(7)
    assert route.call_count == 3


@respx.mock
async def test_the_proxys_429_is_logged_as_budget_exhaustion(
    sleeps: list[float], caplog: pytest.LogCaptureFixture
):
    respx.get(f"{BASE_URL}/movie/7").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "2"}, json=PROXY_429_BODY),
            httpx.Response(200, json={"id": 7, "title": "ok"}),
        ]
    )
    with caplog.at_level(logging.WARNING, logger="upmovies.ingest.tmdb.client"):
        async with _paced_client(retry_max_attempts=5) as c:
            await c.movie_details(7)
    [record] = caplog.records
    assert "tmdb-proxy budget exhausted on the bulk lane" in record.getMessage()
    assert "/3/movie/7" in record.getMessage()
    assert "TMDB throttled" not in record.getMessage()


@respx.mock
async def test_tmdbs_own_429_is_logged_as_throttling(
    sleeps: list[float], caplog: pytest.LogCaptureFixture
):
    respx.get(f"{BASE_URL}/movie/7").mock(
        side_effect=[
            httpx.Response(429, json={"status_code": 25, "status_message": "Over the limit."}),
            httpx.Response(200, json={"id": 7, "title": "ok"}),
        ]
    )
    with caplog.at_level(logging.WARNING, logger="upmovies.ingest.tmdb.client"):
        async with _paced_client(retry_max_attempts=5) as c:
            await c.movie_details(7)
    [record] = caplog.records
    assert "TMDB throttled the request" in record.getMessage()
    assert "budget exhausted" not in record.getMessage()


@respx.mock
async def test_movie_details_captures_raw_payload_including_unmodeled_keys():
    payload = {
        "id": 27205,
        "title": "Inception",
        "status": "Released",
        "imdb_id": "tt1375666",
        "genres": [{"id": 28, "name": "Action"}],
        "production_code": "ABC-123",  # a key our DTO does not model
    }
    respx.get(f"{BASE_URL}/movie/27205").mock(return_value=httpx.Response(200, json=payload))
    async with _client() as c:
        details = await c.movie_details(27205)
    assert details.tmdb_raw == payload
    assert details.tmdb_raw["production_code"] == "ABC-123"
    assert [g.id for g in details.genres] == [28]


@respx.mock
async def test_movie_details_sends_append_to_response_with_release_dates():
    """movie_details must issue exactly one request with release_dates in append_to_response."""
    route = respx.get(f"{BASE_URL}/movie/27205").mock(
        return_value=httpx.Response(200, json=make_details(27205))
    )
    async with _client() as c:
        await c.movie_details(27205)

    assert route.call_count == 1
    params = route.calls.last.request.url.params
    atr = params.get("append_to_response", "")
    assert "release_dates" in atr.split(",")


@respx.mock
async def test_movie_details_sends_append_to_response_with_alternative_titles():
    """movie_details must issue one request with alternative_titles in append_to_response."""
    route = respx.get(f"{BASE_URL}/movie/27205").mock(
        return_value=httpx.Response(200, json=make_details(27205))
    )
    async with _client() as c:
        await c.movie_details(27205)

    assert route.call_count == 1
    params = route.calls.last.request.url.params
    atr = params.get("append_to_response", "")
    assert "alternative_titles" in atr.split(",")


@respx.mock
async def test_movie_details_parses_appended_alternative_titles_block_and_captures_in_raw():
    """When the response includes an appended alternative_titles block, it must parse into
    details.alternative_titles and also be present verbatim in details.tmdb_raw."""
    alternative_titles_block = {
        "titles": [
            {
                "iso_3166_1": "DE",
                "title": "Inception - Der Film",
                "type": "",
            }
        ]
    }
    payload = make_details(27205, alternative_titles=alternative_titles_block)
    respx.get(f"{BASE_URL}/movie/27205").mock(return_value=httpx.Response(200, json=payload))
    async with _client() as c:
        details = await c.movie_details(27205)

    # Parsed into typed DTO
    assert details.alternative_titles is not None
    assert details.alternative_titles.titles[0].iso_3166_1 == "DE"
    assert details.alternative_titles.titles[0].title == "Inception - Der Film"
    # Also present in raw payload
    assert details.tmdb_raw["alternative_titles"] == alternative_titles_block


@respx.mock
async def test_movie_details_sends_append_to_response_with_credits():
    """movie_details must issue exactly one request with credits in append_to_response."""
    route = respx.get(f"{BASE_URL}/movie/27205").mock(
        return_value=httpx.Response(200, json=make_details(27205))
    )
    async with _client() as c:
        await c.movie_details(27205)

    assert route.call_count == 1
    params = route.calls.last.request.url.params
    atr = params.get("append_to_response", "")
    assert "credits" in atr.split(",")


@respx.mock
async def test_movie_details_parses_appended_credits_block_and_captures_in_raw():
    """When the response includes an appended credits block, it must parse into
    details.credits (TMDBCredits) and also be present verbatim in details.tmdb_raw."""
    credits_block = {
        "cast": [
            {
                "id": 6193,
                "name": "Leonardo DiCaprio",
                "credit_id": "52fe4251c3a36847f8014199",
                "character": "Cobb",
                "order": 0,
            }
        ],
        "crew": [
            {
                "id": 525,
                "name": "Christopher Nolan",
                "credit_id": "52fe4251c3a36847f8014201",
                "department": "Directing",
                "job": "Director",
            }
        ],
    }
    payload = make_details(27205, credits=credits_block)
    respx.get(f"{BASE_URL}/movie/27205").mock(return_value=httpx.Response(200, json=payload))
    async with _client() as c:
        details = await c.movie_details(27205)

    # Parsed into typed DTO
    assert isinstance(details.credits, TMDBCredits)
    assert len(details.credits.cast) == 1
    assert details.credits.cast[0].name == "Leonardo DiCaprio"
    assert details.credits.cast[0].character == "Cobb"
    assert len(details.credits.crew) == 1
    assert details.credits.crew[0].job == "Director"
    # Also present in raw payload
    assert details.tmdb_raw["credits"] == credits_block


@respx.mock
async def test_movie_details_parses_appended_release_dates_block_and_captures_in_raw():
    """When the response includes an appended release_dates block, it must parse into
    details.release_dates and also be present verbatim in details.tmdb_raw."""
    release_dates_block = {
        "results": [
            {
                "iso_3166_1": "US",
                "release_dates": [
                    {
                        "certification": "PG-13",
                        "iso_639_1": "",
                        "note": "",
                        "release_date": "2010-07-16T00:00:00.000Z",
                        "type": 3,
                    }
                ],
            }
        ]
    }
    payload = make_details(27205, release_dates=release_dates_block)
    respx.get(f"{BASE_URL}/movie/27205").mock(return_value=httpx.Response(200, json=payload))
    async with _client() as c:
        details = await c.movie_details(27205)

    # Parsed into typed DTO
    assert details.release_dates is not None
    assert details.release_dates.results[0].iso_3166_1 == "US"
    assert details.release_dates.results[0].release_dates[0].type == 3
    # Also present in raw payload
    assert details.tmdb_raw["release_dates"] == release_dates_block


@respx.mock
async def test_person_movie_credits_parses_cast_and_crew_roles():
    respx.get(f"{BASE_URL}/person/42/movie_credits").mock(
        return_value=httpx.Response(
            200,
            json=make_person_movie_credits(
                42,
                cast=[make_credit_entry(1, order=0, character="Her")],
                crew=[make_credit_entry(2, department="Directing", job="Director")],
            ),
        )
    )
    async with _client() as c:
        credits = await c.person_movie_credits(42)

    assert isinstance(credits, TMDBPersonMovieCredits)
    assert credits.id == 42
    assert [(e.id, e.order) for e in credits.cast] == [(1, 0)]
    assert [(e.id, e.job) for e in credits.crew] == [(2, "Director")]


@respx.mock
async def test_person_movie_credits_reads_undated_entries_as_none():
    # TMDB sends "" for an unannounced film on this endpoint, and null elsewhere; both
    # must land as None so callers never special-case the empty string.
    respx.get(f"{BASE_URL}/person/42/movie_credits").mock(
        return_value=httpx.Response(
            200,
            json=make_person_movie_credits(
                42,
                cast=[
                    make_credit_entry(1, release_date=""),
                    make_credit_entry(2, release_date=None),
                    make_credit_entry(3, release_date="2027-01-01"),
                ],
                crew=[make_credit_entry(4, job="Director")],
            ),
        )
    )
    async with _client() as c:
        credits = await c.person_movie_credits(42)

    assert [e.release_date for e in credits.cast] == [None, None, date(2027, 1, 1)]
    assert [e.release_date for e in credits.crew] == [None]


@respx.mock
async def test_person_movie_credits_handles_a_person_with_no_credits():
    respx.get(f"{BASE_URL}/person/42/movie_credits").mock(
        return_value=httpx.Response(200, json=make_person_movie_credits(42))
    )
    async with _client() as c:
        credits = await c.person_movie_credits(42)

    assert credits.id == 42
    assert credits.cast == []
    assert credits.crew == []


@respx.mock
async def test_person_movie_credits_does_not_retry_on_404():
    route = respx.get(f"{BASE_URL}/person/9999/movie_credits").mock(
        return_value=httpx.Response(404)
    )
    async with _client() as c:
        with pytest.raises(httpx.HTTPStatusError):
            await c.person_movie_credits(9999)

    assert route.call_count == 1


# --- 404 is its own outcome, and no error message carries the API key (NEU-1124) ---


@respx.mock
async def test_movie_details_raises_tmdb_not_found_on_404():
    """A deleted TMDB entry is a *terminal* outcome, distinguishable from an outage.

    The sweep's consecutive-failure guard aborts a pass on what it reads as a TMDB outage;
    without a distinct type, eleven permanently deleted ids at the head of the refresh queue
    look exactly like TMDB falling over, which is what killed the 2026-08-11 run.
    """
    respx.get(f"{BASE_URL}/movie/9999").mock(return_value=httpx.Response(404))
    async with _client() as c:
        with pytest.raises(TMDBNotFound):
            await c.movie_details(9999)


@respx.mock
async def test_person_movie_credits_raises_tmdb_not_found_on_404():
    respx.get(f"{BASE_URL}/person/9999/movie_credits").mock(return_value=httpx.Response(404))
    async with _client() as c:
        with pytest.raises(TMDBNotFound):
            await c.person_movie_credits(9999)


@respx.mock
async def test_server_error_is_not_a_tmdb_not_found():
    """The distinction has to cut both ways, or the guard stops catching real outages."""
    respx.get(f"{BASE_URL}/movie/500").mock(return_value=httpx.Response(503))
    async with _client(retry_max_attempts=2) as c:
        with pytest.raises(httpx.HTTPStatusError) as excinfo:
            await c.movie_details(500)
    assert not isinstance(excinfo.value, TMDBNotFound)


@respx.mock
async def test_tmdb_not_found_is_still_caught_as_an_httpx_error():
    """Existing `except httpx.HTTPError` handlers must keep working unchanged."""
    respx.get(f"{BASE_URL}/movie/9999").mock(return_value=httpx.Response(404))
    async with _client() as c:
        with pytest.raises(httpx.HTTPError):
            await c.movie_details(9999)


@respx.mock
async def test_search_movie_sends_the_query_and_the_primary_release_year():
    route = respx.get(f"{BASE_URL}/search/movie").mock(
        return_value=httpx.Response(
            200,
            json={
                "page": 1,
                "total_pages": 1,
                "total_results": 1,
                "results": [{"id": 438631, "title": "Dune", "release_date": "2021-09-15"}],
            },
        )
    )
    async with _client() as c:
        hits = await c.search_movie("Dune", 2021)

    assert [(h.id, h.title, h.release_date) for h in hits] == [(438631, "Dune", date(2021, 9, 15))]
    params = route.calls.last.request.url.params
    assert params.get("query") == "Dune"
    assert params.get("primary_release_year") == "2021"
    assert params.get("page") == "1"
    # `year` matches a release in any country, which would let an import place a 1977 title on
    # a modern restoration; `primary_release_year` is the narrower filter and the one used.
    assert params.get("year") is None


@respx.mock
async def test_search_movie_omits_the_year_when_there_is_none():
    route = respx.get(f"{BASE_URL}/search/movie").mock(
        return_value=httpx.Response(
            200, json={"page": 1, "total_pages": 1, "total_results": 0, "results": []}
        )
    )
    async with _client() as c:
        assert await c.search_movie("Untitled Project") == []
    assert route.calls.last.request.url.params.get("primary_release_year") is None


def test_production_call_sites_build_clients_through_from_settings():
    """`from_settings` is the one production constructor: it reads the base URL and the retry
    budget from settings and takes the lane. A client built raw would skip all three, and no
    behavioural test would notice (NEU-1399 D-6, kept by NEU-2701 once the shared limiter it
    first guarded was gone)."""
    root = Path(__file__).resolve().parents[4]
    offenders = [
        f"{path.relative_to(root)}:{n}"
        for d in ("src/upmovies", "scripts")
        for path in sorted((root / d).rglob("*.py"))
        if path != root / "src/upmovies/ingest/tmdb/client.py"
        for n, line in enumerate(path.read_text().splitlines(), 1)
        if "TMDBClient(" in line
    ]
    assert not offenders, (
        "build TMDB clients with `TMDBClient.from_settings(settings)` so they take the base "
        f"URL and retry budget from settings: {', '.join(offenders)}"
    )


# --- tmdb-proxy caller and lane headers (NEU-2698) ---------------------------------------------


def _proxy_settings() -> Settings:
    return Settings(TMDB_BASE_URL=BASE_URL)  # type: ignore[call-arg]


@respx.mock
async def test_a_default_client_names_backlotter_and_sends_no_priority():
    """The default lane is `bulk`, which tmdb-proxy assumes when the header is absent."""
    route = respx.get(f"{BASE_URL}/movie/1").mock(
        return_value=httpx.Response(200, json=make_details(tmdb_id=1))
    )
    async with TMDBClient.from_settings(_proxy_settings()) as client:
        await client.movie_details(1)

    headers = route.calls.last.request.headers
    assert headers["X-TMDB-Client"] == "backlotter"
    assert "X-TMDB-Priority" not in headers


@respx.mock
async def test_an_interactive_client_asks_for_the_interactive_lane():
    route = respx.post(f"{BASE_URL}/authentication/session/new").mock(
        return_value=httpx.Response(200, json={"success": True, "session_id": "sess-1"})
    )
    async with TMDBClient.from_settings(_proxy_settings(), priority="interactive") as client:
        await client.create_session("tok-abc")

    headers = route.calls.last.request.headers
    assert headers["X-TMDB-Client"] == "backlotter"
    assert headers["X-TMDB-Priority"] == "interactive"


_INTERACTIVE_FLOWS = [
    ("src/upmovies/routers/imports_tmdb.py", "start_tmdb_import"),
    ("src/upmovies/routers/imports_tmdb.py", "tmdb_import_callback"),
    ("src/upmovies/ingest/imports/tmdb_account.py", "run_tmdb_import"),
    ("src/upmovies/ingest/imports/runner.py", "run_letterboxd_import"),
]


@pytest.mark.parametrize(("module", "function"), _INTERACTIVE_FLOWS)
def test_the_flows_a_person_waits_on_build_interactive_clients(module: str, function: str):
    """A flow left on the default lane still works, so only a structural check notices it
    queueing behind a sweep at tmdb-proxy (NEU-2698, ops spec decision 8)."""
    root = Path(__file__).resolve().parents[4]
    tree = ast.parse((root / module).read_text())
    [func] = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.AsyncFunctionDef | ast.FunctionDef) and node.name == function
    ]
    builds = [
        node
        for node in ast.walk(func)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "from_settings"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "TMDBClient"
    ]
    assert builds, f"{module}:{function} no longer builds a TMDB client"
    for call in builds:
        priority = next((k.value for k in call.keywords if k.arg == "priority"), None)
        assert isinstance(priority, ast.Constant) and priority.value == "interactive", (
            f"{module}:{call.lineno} builds a bulk TMDB client in a flow a person waits on; "
            'pass `priority="interactive"`'
        )


# --- v3 user authorization (D-16) ------------------------------------------------------------


def _movie_page(page: int, total_pages: int, ids: list[int]) -> dict:
    return {
        "page": page,
        "total_pages": total_pages,
        "total_results": total_pages * len(ids),
        "results": [
            {"id": i, "title": f"Film {i}", "release_date": "2021-01-01", "popularity": 1.0}
            for i in ids
        ],
    }


@respx.mock
async def test_create_request_token_returns_the_token():
    route = respx.get(f"{BASE_URL}/authentication/token/new").mock(
        return_value=httpx.Response(
            200,
            json={
                "success": True,
                "expires_at": "2026-09-17 20:00:00 UTC",
                "request_token": "tok-abc",
            },
        )
    )
    async with _client() as client:
        assert await client.create_request_token() == "tok-abc"
    assert route.called


@respx.mock
async def test_create_session_posts_the_request_token_and_returns_the_session_id():
    route = respx.post(f"{BASE_URL}/authentication/session/new").mock(
        return_value=httpx.Response(200, json={"success": True, "session_id": "sess-1"})
    )
    async with _client() as client:
        assert await client.create_session("tok-abc") == "sess-1"

    assert json.loads(route.calls.last.request.content) == {"request_token": "tok-abc"}


@respx.mock
async def test_an_unapproved_request_token_is_a_rejection_not_a_bare_http_error():
    # TMDB answers 401 with its own status_code 3 when the user never approved the token.
    respx.post(f"{BASE_URL}/authentication/session/new").mock(
        return_value=httpx.Response(
            401,
            json={"success": False, "status_code": 3, "status_message": "Authentication failed"},
        )
    )
    async with _client(retry_max_attempts=1) as client:
        with pytest.raises(TMDBAuthRejected):
            await client.create_session("tok-abc")


@respx.mock
async def test_a_dead_api_key_is_not_reported_as_a_rejected_token():
    # Status code 7 is *our* credential, not the user's approval. Reporting it as a rejection
    # would send the user back to the approve screen forever against a broken deployment.
    respx.post(f"{BASE_URL}/authentication/session/new").mock(
        return_value=httpx.Response(
            401, json={"success": False, "status_code": 7, "status_message": "Invalid API key"}
        )
    )
    async with _client(retry_max_attempts=1) as client:
        with pytest.raises(httpx.HTTPStatusError) as excinfo:
            await client.create_session("tok-abc")
    assert not isinstance(excinfo.value, TMDBAuthRejected)


@respx.mock
async def test_account_reads_the_id_and_username_under_the_session():
    route = respx.get(f"{BASE_URL}/account").mock(
        return_value=httpx.Response(200, json={"id": 42, "username": "cinephile", "name": "X"})
    )
    async with _client() as client:
        account = await client.account("sess-1")

    assert (account.id, account.username) == (42, "cinephile")
    assert route.calls.last.request.url.params["session_id"] == "sess-1"


@respx.mock
async def test_account_watchlist_movies_pages_until_total_pages():
    route = respx.get(f"{BASE_URL}/account/42/watchlist/movies").mock(
        side_effect=lambda request: httpx.Response(
            200,
            json=_movie_page(
                int(request.url.params["page"]), 3, [int(request.url.params["page"]) * 10]
            ),
        )
    )
    async with _client() as client:
        movies = await client.account_watchlist_movies(42, "sess-1")

    assert [m.id for m in movies] == [10, 20, 30]
    assert [c.request.url.params["page"] for c in route.calls] == ["1", "2", "3"]
    assert route.calls.last.request.url.params["session_id"] == "sess-1"


@respx.mock
async def test_account_favorite_movies_pages_the_favorites_endpoint():
    respx.get(f"{BASE_URL}/account/42/favorite/movies").mock(
        return_value=httpx.Response(200, json=_movie_page(1, 1, [7, 8]))
    )
    async with _client() as client:
        movies = await client.account_favorite_movies(42, "sess-1")

    assert [m.id for m in movies] == [7, 8]
    assert [m.title for m in movies] == ["Film 7", "Film 8"]


@respx.mock
async def test_the_row_cap_stops_the_paging_rather_than_slicing_the_result():
    # The cap reaches into the paging: an account with a five-figure watchlist costs the pages
    # the import will use, not every page and then a slice.
    route = respx.get(f"{BASE_URL}/account/42/watchlist/movies").mock(
        side_effect=lambda request: httpx.Response(
            200, json=_movie_page(int(request.url.params["page"]), 50, [1, 2])
        )
    )
    async with _client() as client:
        movies = await client.account_watchlist_movies(42, "sess-1", limit=3)

    assert len(movies) == 3
    assert len(route.calls) == 2


@respx.mock
async def test_an_empty_page_ends_the_paging():
    # A total_pages TMDB overstates must not become an unbounded loop.
    respx.get(f"{BASE_URL}/account/42/favorite/movies").mock(
        return_value=httpx.Response(200, json=_movie_page(1, 9, []))
    )
    async with _client() as client:
        assert await client.account_favorite_movies(42, "sess-1") == []


@respx.mock
async def test_delete_session_sends_the_session_id():
    route = respx.delete(f"{BASE_URL}/authentication/session").mock(
        return_value=httpx.Response(200, json={"success": True})
    )
    async with _client() as client:
        await client.delete_session("sess-1")

    assert json.loads(route.calls.last.request.content) == {"session_id": "sess-1"}


@respx.mock
async def test_search_person_sends_the_query_and_parses_the_scoring_fields():
    route = respx.get(f"{BASE_URL}/search/person").mock(
        return_value=httpx.Response(
            200,
            json=make_person_search_page(
                results=[
                    make_person_search_hit(
                        2037,
                        name="Cillian Murphy",
                        known_for_department="Acting",
                        popularity=41.2,
                        known_for=[
                            {"id": 872585, "media_type": "movie", "title": "Oppenheimer"},
                            {"id": 63247, "media_type": "tv", "name": "Peaky Blinders"},
                        ],
                    )
                ]
            ),
        )
    )
    async with _client() as c:
        hits = await c.search_person("Cillian Murphy")

    assert [h.id for h in hits] == [2037]
    hit = hits[0]
    assert hit.name == "Cillian Murphy"
    # The three fields D-21's scorer reads off the hit itself: department vs the role the
    # article gives them, popularity as a tiebreak, and the known-for overlap.
    assert hit.known_for_department == "Acting"
    assert hit.popularity == 41.2
    assert [k.display_title for k in hit.known_for] == ["Oppenheimer", "Peaky Blinders"]

    params = route.calls.last.request.url.params
    assert params.get("query") == "Cillian Murphy"
    assert params.get("page") == "1"


@respx.mock
async def test_search_person_returns_empty_for_a_name_tmdb_does_not_know():
    respx.get(f"{BASE_URL}/search/person").mock(
        return_value=httpx.Response(200, json=make_person_search_page(results=[]))
    )
    async with _client() as c:
        assert await c.search_person("Nobody At All") == []


@respx.mock
async def test_search_person_retries_a_server_error():
    route = respx.get(f"{BASE_URL}/search/person").mock(
        side_effect=[
            httpx.Response(500),
            httpx.Response(200, json=make_person_search_page(results=[make_person_search_hit(1)])),
        ]
    )
    async with _client() as c:
        hits = await c.search_person("Retry Me")

    assert [h.id for h in hits] == [1]
    assert route.call_count == 2


# --- /movie/{id}/watch/providers (D-27) ----------------------------------------


@respx.mock
async def test_watch_providers_parses_every_monetization_type():
    respx.get(f"{BASE_URL}/movie/550/watch/providers").mock(
        return_value=httpx.Response(
            200, json=make_watch_providers(550, flatrate=[8], rent=[2], buy=[3])
        )
    )
    async with _client() as c:
        payload = await c.watch_providers(550)

    us = payload.results["US"]
    assert ([p.provider_id for p in us.flatrate], [p.provider_id for p in us.rent]) == ([8], [2])
    assert [p.provider_id for p in us.buy] == [3]
    assert us.link is not None


@respx.mock
async def test_watch_providers_reads_a_film_nobody_carries_as_empty_results():
    """TMDB answers 200 with an empty `results` for a film no provider holds — the ordinary
    case for anything unreleased. It must not be mistaken for a 404."""
    respx.get(f"{BASE_URL}/movie/551/watch/providers").mock(
        return_value=httpx.Response(200, json=make_watch_providers(551))
    )
    async with _client() as c:
        payload = await c.watch_providers(551)

    assert payload.results == {}


@respx.mock
async def test_watch_providers_drops_ad_supported_and_free_tiers():
    """`ads` and `free` are deliberately not modelled (D-27): folding them into `flatrate`
    would card a `now_available` beat the product does not mean."""
    respx.get(f"{BASE_URL}/movie/552/watch/providers").mock(
        return_value=httpx.Response(
            200,
            json=make_watch_providers(
                552,
                regions={
                    "US": {
                        "link": "https://example.test/watch",
                        "flatrate": [{"provider_id": 8, "provider_name": "Eight"}],
                        "ads": [{"provider_id": 613, "provider_name": "Freevee"}],
                        "free": [{"provider_id": 300, "provider_name": "Gratis"}],
                    }
                },
            ),
        )
    )
    async with _client() as c:
        payload = await c.watch_providers(552)

    assert [p.provider_id for p in payload.results["US"].flatrate] == [8]
    assert not hasattr(payload.results["US"], "ads")


@respx.mock
async def test_watch_providers_raises_tmdb_not_found_on_404():
    """The poll disposes of a deleted film rather than counting it as an outage, which needs
    the 404 told apart from a transport failure."""
    respx.get(f"{BASE_URL}/movie/9999/watch/providers").mock(return_value=httpx.Response(404))
    async with _client() as c:
        with pytest.raises(TMDBNotFound):
            await c.watch_providers(9999)


# --- /movie/{id}/videos (D-35) -------------------------------------------------


@respx.mock
async def test_movie_videos_parses_the_fields_the_ledger_stores():
    respx.get(f"{BASE_URL}/movie/560/videos").mock(
        return_value=httpx.Response(200, json=make_videos(560, [make_video("abc123")]))
    )
    async with _client() as c:
        payload = await c.movie_videos(560)

    (video,) = payload.results
    assert (video.key, video.site, video.type) == ("abc123", "YouTube", "Trailer")
    assert video.published_at == datetime(2026, 9, 1, 15, 0, tzinfo=UTC)


@respx.mock
async def test_movie_videos_reads_a_film_with_nothing_to_watch_as_empty_results():
    """A 200 with an empty list — the ordinary answer for an unannounced title, and the reason
    the poll's scoped set can include films years from release without erroring."""
    respx.get(f"{BASE_URL}/movie/561/videos").mock(
        return_value=httpx.Response(200, json=make_videos(561))
    )
    async with _client() as c:
        payload = await c.movie_videos(561)

    assert payload.results == []


@respx.mock
async def test_movie_videos_keeps_types_it_does_not_card():
    """The cut down to YouTube trailers is the caller's rule, not the wire format's: the ledger
    stores every video so a relabelled teaser is not mistaken for a new one."""
    respx.get(f"{BASE_URL}/movie/562/videos").mock(
        return_value=httpx.Response(
            200,
            json=make_videos(562, [make_video("t", type="Teaser"), make_video("c", type="Clip")]),
        )
    )
    async with _client() as c:
        payload = await c.movie_videos(562)

    assert [v.type for v in payload.results] == ["Teaser", "Clip"]


@respx.mock
async def test_movie_release_dates_parses_the_payload_the_rebuild_reads():
    """The same schema `movie_details` appends, read on its own for a released film
    (NEU-1532); the payload's top-level `id` is dropped by `extra="ignore"`."""
    respx.get(f"{BASE_URL}/movie/563/release_dates").mock(
        return_value=httpx.Response(
            200, json=make_release_dates(563, ("US", 3, "2026-07-29"), ("US", 4, "2026-10-14"))
        )
    )
    async with _client() as c:
        payload = await c.movie_release_dates(563)

    (us,) = payload.results
    assert us.iso_3166_1 == "US"
    assert [(r.type, r.release_date) for r in us.release_dates] == [
        (3, datetime(2026, 7, 29, tzinfo=UTC)),
        (4, datetime(2026, 10, 14, tzinfo=UTC)),
    ]


@respx.mock
async def test_movie_release_dates_raises_tmdb_not_found_on_404():
    respx.get(f"{BASE_URL}/movie/9997/release_dates").mock(return_value=httpx.Response(404))
    async with _client() as c:
        with pytest.raises(TMDBNotFound):
            await c.movie_release_dates(9997)


@respx.mock
async def test_movie_videos_raises_tmdb_not_found_on_404():
    """Same contract as every other id-addressed method: the poll tombstones a deleted film
    rather than counting it as an outage."""
    respx.get(f"{BASE_URL}/movie/9998/videos").mock(return_value=httpx.Response(404))
    async with _client() as c:
        with pytest.raises(TMDBNotFound):
            await c.movie_videos(9998)
