"""Async TMDB v3 client with bounded retry/backoff, reached through tmdb-proxy.
Self-contained (no DB); callers parse nothing — methods return typed DTOs.

No rate limiter and no credential live here. tmdb-proxy holds both: the one TMDB credential and
the one TMDB budget shared with tvbf (ops ADR-0012, "TMDB traffic from the VM goes through one
proxy"). The proxy queues a request until the budget allows it, and answers 429 only once the
request has waited past its deadline. This client's part is to retry that 429 a bounded number
of times (NEU-2701)."""

import asyncio
import logging
import re
from typing import Any, Literal

import httpx

from upmovies.config import Settings
from upmovies.ingest.tmdb.schemas import (
    TMDBAccount,
    TMDBAccountMoviesResponse,
    TMDBCollectionSearchHit,
    TMDBCollectionSearchResponse,
    TMDBCompanySearchHit,
    TMDBCompanySearchResponse,
    TMDBDiscoverResponse,
    TMDBMovieDetails,
    TMDBMovieSummary,
    TMDBPersonDetails,
    TMDBPersonMovieCredits,
    TMDBPersonSearchHit,
    TMDBPersonSearchResponse,
    TMDBReleaseDates,
    TMDBRequestToken,
    TMDBSearchResponse,
    TMDBSessionResponse,
    TMDBVideos,
    TMDBWatchProviders,
)

logger = logging.getLogger(__name__)


class TMDBNotFound(httpx.HTTPStatusError):
    """TMDB has no entry at this id — a 404, not a transport or server failure.

    Its own type because the two mean opposite things to a pipeline. A 5xx or a timeout is an
    *outage*: retrying later is right, and a run of them should abort the pass before it burns
    thousands of requests. A 404 is *terminal* — the entry is gone from TMDB and no retry
    brings it back — so counting one toward a consecutive-failure guard reads a permanent
    condition as a temporary one. That is the 2026-08-11 sweep incident (NEU-1124): eleven
    deleted ids sorted to the head of a stalest-first queue tripped an abort built for an
    outage.

    Subclasses `httpx.HTTPStatusError` so every existing `except httpx.HTTPError` still
    catches it unchanged; a caller that wants to tell the two apart puts a narrower clause
    ahead of its own.
    """


class TMDBAuthRejected(httpx.HTTPStatusError):
    """TMDB refused a request token at `/authentication/session/new` (D-16).

    The user's half of the approve flow failing — they closed the page without approving, the
    token expired at TMDB's end, or it has already been spent — and therefore a 400 to whoever
    called the callback route, not a server fault. Its own type for the same reason
    `TMDBNotFound` is one: the caller needs to tell a condition it can report from one it can
    only log."""


TMDB_INVALID_API_KEY = 7
"""TMDB's own `status_code` for a dead API key, which it also answers 401 for.

The key is tmdb-proxy's now, not this app's, but TMDB's answer reaches here unchanged. Read so
that the one 401 meaning *our deployment is broken* is not reported to a user as "you did not
approve": they would retry the approve screen forever against a key that is the actual fault.
Every other 401 from that endpoint is the token."""


def _is_rejected_token(resp: httpx.Response) -> bool:
    """Whether a failed `/authentication/session/new` is the token's fault rather than ours."""
    if resp.status_code != httpx.codes.UNAUTHORIZED:
        return False
    try:
        body = resp.json()
    except ValueError:
        return True
    return not (isinstance(body, dict) and body.get("status_code") == TMDB_INVALID_API_KEY)


TMDBPriority = Literal["interactive", "bulk"]
"""The tmdb-proxy lane a client's requests queue in (ops `ops-tmdb-proxy-project-spec.md`,
decision 8). `interactive` is for a call a person is waiting on; everything else is `bulk`."""

TMDB_CLIENT_NAME = "backlotter"
"""This app's caller name at tmdb-proxy, sent as `X-TMDB-Client` on every request. The proxy
answers 400 to a request without it."""


RETRY_BACKOFF_CAP_SECONDS = 30.0
"""The longest the client waits between two attempts when no usable `Retry-After` says how long
(ops `ops-tmdb-proxy-project-spec.md`, *Cutover* step 3)."""

_DELTA_SECONDS = re.compile(r"[0-9]+")


def _retry_after_seconds(resp: httpx.Response) -> int | None:
    """The response's `Retry-After` as whole seconds, or `None` when it has none we can read.

    Only the delta-seconds form counts, which is the one tmdb-proxy sends. An HTTP-date, a
    fraction or anything else is unreadable rather than an error: before NEU-2701 a value like
    `abc` raised `ValueError` out of the retry loop, failing the request it was meant to retry.
    """
    value = resp.headers.get("Retry-After", "").strip()
    return int(value) if _DELTA_SECONDS.fullmatch(value) else None


def _is_proxy_429(resp: httpx.Response) -> bool:
    """Whether a 429 is tmdb-proxy's own (the shared budget is spent) rather than TMDB's.

    The proxy marks every answer of its own with `"proxy": true` in the body, and it never
    passes TMDB's 429 through, so in practice every 429 here is the proxy's. TMDB's is still
    told apart, for a client pointed straight at TMDB."""
    try:
        body = resp.json()
    except ValueError:
        return False
    return isinstance(body, dict) and body.get("proxy") is True


class TMDBClient:
    """Async context manager over httpx, pointed at tmdb-proxy by `TMDB_BASE_URL`.

    It sends no credential: the proxy adds its own to every request (ops ADR-0012).

    Every request carries `X-TMDB-Client: backlotter`, and `X-TMDB-Priority: interactive`
    when the client was built with that priority. The lane is chosen when the client is built,
    not per method, so a flow a person waits on builds its own interactive client and code
    shared with bulk work uses whichever client it is handed (NEU-2698). Without the header the
    proxy queues the request as `bulk`. `tests/unit/ingest/tmdb/test_client.py` pins the four
    interactive flows it lists to an interactive client; a new flow a person waits on joins
    that list.

    **Build production clients with `TMDBClient.from_settings(settings)`**, the one place the
    base URL, the retry budget and the lane are read from settings. The raw constructor is for
    tests, and `tests/unit/ingest/tmdb/test_client.py` fails if a `src/` or `scripts/` call
    site uses it.

    Retries are bounded by `retry_max_attempts`, which counts every attempt: a timeout, a 5xx
    and a 429 each spend one. A 429 waits for its `Retry-After`; everything else, and a 429
    without a readable one, backs off at `retry_base_delay * 2**n`, capped at
    `RETRY_BACKOFF_CAP_SECONDS`. The last failure raises as it would have without a retry.
    """

    def __init__(
        self,
        base_url: str,
        retry_max_attempts: int = 5,
        retry_base_delay: float = 0.5,
        timeout: float = 30.0,
        *,
        priority: TMDBPriority = "bulk",
    ):
        self._base_url = base_url.rstrip("/")
        self._retry_max = retry_max_attempts
        self._retry_base = retry_base_delay
        headers = {"X-TMDB-Client": TMDB_CLIENT_NAME}
        if priority == "interactive":
            headers["X-TMDB-Priority"] = "interactive"
        self._priority = priority
        self._client = httpx.AsyncClient(timeout=timeout, headers=headers)

    @classmethod
    def from_settings(cls, settings: Settings, *, priority: TMDBPriority = "bulk") -> "TMDBClient":
        """Build a production client from the app settings.

        `priority="interactive"` is for the flows a person waits on: the TMDB approve start and
        callback, the TMDB watchlist import task and the Letterboxd import.
        """
        return cls(
            base_url=settings.tmdb_base_url,
            retry_max_attempts=settings.tmdb_retry_max_attempts,
            priority=priority,
        )

    async def __aenter__(self) -> "TMDBClient":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._client.aclose()

    def _backoff(self, attempt: int) -> float:
        return min(self._retry_base * (2**attempt), RETRY_BACKOFF_CAP_SECONDS)

    async def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        attempt = 0
        while True:
            try:
                resp = await self._client.request(method, url, **kwargs)
            except (httpx.TimeoutException, httpx.NetworkError):
                if attempt + 1 >= self._retry_max:
                    raise
                await asyncio.sleep(self._backoff(attempt))
                attempt += 1
                continue

            if resp.status_code == httpx.codes.TOO_MANY_REQUESTS:
                if attempt + 1 >= self._retry_max:
                    self._log_429(resp, wait=None, attempt=attempt)
                    self._raise_for_status(resp)
                retry_after = _retry_after_seconds(resp)
                wait = self._backoff(attempt) if retry_after is None else retry_after
                self._log_429(resp, wait=wait, attempt=attempt)
                await asyncio.sleep(wait)
                attempt += 1
                continue

            if 500 <= resp.status_code < 600:
                if attempt + 1 >= self._retry_max:
                    self._raise_for_status(resp)
                await asyncio.sleep(self._backoff(attempt))
                attempt += 1
                continue

            self._raise_for_status(resp)
            return resp

    def _log_429(self, resp: httpx.Response, *, wait: float | None, attempt: int) -> None:
        """One WARNING per 429, saying whose it was.

        The proxy's 429 means the shared TMDB budget stayed spent for the whole of its wait, so
        the budget or the load needs looking at in ops. TMDB's means TMDB itself throttled us,
        which behind the proxy should not happen at all. The two are different alerts.
        """
        cause = (
            f"tmdb-proxy budget exhausted on the {self._priority} lane"
            if _is_proxy_429(resp)
            else "TMDB throttled the request"
        )
        outcome = "giving up" if wait is None else f"retrying in {wait:g}s"
        logger.warning(
            "%s (429 on %s %s), attempt %d of %d, %s",
            cause,
            resp.request.method,
            resp.request.url.path,
            attempt + 1,
            self._retry_max,
            outcome,
        )

    def _raise_for_status(self, resp: httpx.Response) -> None:
        """`resp.raise_for_status()`, with a 404 given its own type (`TMDBNotFound`)."""
        if not resp.is_error:
            return
        message = f"{resp.status_code} {resp.reason_phrase} for url '{resp.request.url}'"
        error = TMDBNotFound if resp.status_code == httpx.codes.NOT_FOUND else httpx.HTTPStatusError
        raise error(message, request=resp.request, response=resp)

    async def discover_movies(self, *, page: int = 1, **params: str | int) -> TMDBDiscoverResponse:
        """Page through `/discover/movie`. Extra keyword args are passed through as
        query params (e.g. sort_by, primary_release_date.gte, with_release_type)."""
        url = f"{self._base_url}/discover/movie"
        resp = await self._request("GET", url, params={"page": page, **params})
        return TMDBDiscoverResponse.model_validate(resp.json())

    async def search_movie(self, query: str, year: int | None = None) -> list[TMDBMovieSummary]:
        """Search `/search/movie` by title, optionally narrowed to a release year.

        First page only — twenty hits. The caller (`ingest.tmdb.resolution`) matches on an
        exact folded title, so a film that is not in the first page under its own name is not
        going to be matched on the second either; paging would double the request count of an
        import for hits no rule can accept.

        `primary_release_year` rather than `year`: the two are different filters at TMDB, and
        this one asks about the film's first release, which is the date the search results
        themselves carry. `year` matches a release in *any* country in that year, which for a
        back-catalogue film matches a re-release and would let an import place a 1977 title on
        a 2020 restoration."""
        url = f"{self._base_url}/search/movie"
        params: dict[str, str | int] = {"query": query, "page": 1}
        if year is not None:
            params["primary_release_year"] = year
        resp = await self._request("GET", url, params=params)
        return TMDBSearchResponse.model_validate(resp.json()).results

    async def search_person(self, query: str) -> list[TMDBPersonSearchHit]:
        """Search `/search/person` by name — the first candidate source for person
        resolution (D-21).

        First page only — twenty hits — and for a firmer reason than `search_movie`'s: the
        resolver caps its whole candidate union at ten, and the union also includes the film's
        current credits and its recent change stream. A name whose right person is on page two
        of TMDB's own relevance ranking is not going to survive that cap, so the second page
        would cost a request per mention to widen a shortlist that is then truncated.

        No `year`-style narrowing exists here, so nothing is passed beyond the query: TMDB
        ranks person hits by its own popularity signal, which the scorer re-reads from
        `popularity` as a tiebreak rather than trusting as an ordering (D-21)."""
        url = f"{self._base_url}/search/person"
        resp = await self._request("GET", url, params={"query": query, "page": 1})
        return TMDBPersonSearchResponse.model_validate(resp.json()).results

    async def search_company(self, query: str) -> list[TMDBCompanySearchHit]:
        """Search `/search/company` by name — the organisation half of the candidate union
        (EF-12), for a studio a trade story names.

        First page only, and for `search_person`'s reason: the organisation resolver caps its
        union at ten and fills it film-anchored-first, so a company on page two of TMDB's own
        ranking cannot survive the cap and the second page would cost a request per mention to
        widen a shortlist that is then truncated."""
        url = f"{self._base_url}/search/company"
        resp = await self._request("GET", url, params={"query": query, "page": 1})
        return TMDBCompanySearchResponse.model_validate(resp.json()).results

    async def search_collection(self, query: str) -> list[TMDBCollectionSearchHit]:
        """Search `/search/collection` by name — the franchise half of the organisation
        candidate union (EF-12). First page only, on `search_company`'s terms."""
        url = f"{self._base_url}/search/collection"
        resp = await self._request("GET", url, params={"query": query, "page": 1})
        return TMDBCollectionSearchResponse.model_validate(resp.json()).results

    async def movie_details(self, tmdb_id: int) -> TMDBMovieDetails:
        """Fetch full details for a single movie from `/movie/{id}`. Attaches the verbatim
        JSON as `tmdb_raw` so the caller can persist fields we don't model."""
        url = f"{self._base_url}/movie/{tmdb_id}"
        resp = await self._request(
            "GET", url, params={"append_to_response": "credits,release_dates,alternative_titles"}
        )
        data = resp.json()
        details = TMDBMovieDetails.model_validate(data)
        details.tmdb_raw = data
        return details

    async def person_movie_credits(self, person_id: int) -> TMDBPersonMovieCredits:
        """Fetch a person's whole movie filmography from `/person/{id}/movie_credits` —
        one request, undated entries included."""
        url = f"{self._base_url}/person/{person_id}/movie_credits"
        resp = await self._request("GET", url)
        return TMDBPersonMovieCredits.model_validate(resp.json())

    async def person_details(self, person_id: int) -> TMDBPersonDetails:
        """Fetch one person from `/person/{id}` — the only endpoint carrying `birthday` and
        `deathday`, which the sanity holds are decided on (NEU-1370).

        No `append_to_response`: the caller wants the person record and nothing hanging off
        it, and the filmography it might otherwise append is the one thing the sweep already
        reads through `person_movie_credits` on its own cadence.

        A 404 raises `TMDBNotFound` like every other id-addressed method here, so the caller
        can tombstone the person rather than count an outage."""
        url = f"{self._base_url}/person/{person_id}"
        resp = await self._request("GET", url)
        return TMDBPersonDetails.model_validate(resp.json())

    async def watch_providers(self, tmdb_id: int) -> TMDBWatchProviders:
        """Who is carrying a film right now, per region, from `/movie/{id}/watch/providers` —
        the provider poll's one request per film (D-27).

        No `append_to_response`: this hangs off `/movie/{id}`, but the poll set is not the
        refresh set — a film 40 days past its US theatrical date is due a provider read on a
        cadence of its own and almost never due a metadata refresh on the same pass — so
        appending it would tie the two together and cost a full detail payload per poll.

        A 404 raises `TMDBNotFound` like every other id-addressed method here, so the caller
        can dispose of a deleted film rather than count an outage. Note what TMDB does *not*
        404 on: a film nobody carries answers 200 with an empty `results`, which is the
        ordinary case for an unreleased film and means "no offers", not "no film".
        """
        url = f"{self._base_url}/movie/{tmdb_id}/watch/providers"
        resp = await self._request("GET", url)
        return TMDBWatchProviders.model_validate(resp.json())

    async def movie_videos(self, tmdb_id: int) -> TMDBVideos:
        """Every promo video TMDB holds for a film, from `/movie/{id}/videos` — the video
        poll's one request per film (D-35).

        No `append_to_response`, for `watch_providers`' reason: the poll set is not the
        refresh set, so hanging this off `/movie/{id}` would tie a cheap daily read to a full
        detail payload. No `language` either, which leaves TMDB's own default — the answer is
        the film's English-language videos, which is the cut a US-facing product wants and the
        same cut the rest of this client takes.

        A 404 raises `TMDBNotFound` like every other id-addressed method here. A film with no
        videos is a 200 with an empty `results`, which is the ordinary answer for an
        unannounced title and means "nothing yet", not "no film".
        """
        url = f"{self._base_url}/movie/{tmdb_id}/videos"
        resp = await self._request("GET", url)
        return TMDBVideos.model_validate(resp.json())

    async def movie_release_dates(self, tmdb_id: int) -> TMDBReleaseDates:
        """Every release date TMDB holds for a film, from `/movie/{id}/release_dates` — the
        release-date poll's one request per released film (D-26, NEU-1532).

        The same payload `movie_details` appends as `release_dates`, read on its own for
        `movie_videos`' reason: the films this serves have left the refresh set, and a full
        detail payload would be a credits-and-companies read nobody asked for. `extra="ignore"`
        drops the payload's top-level `id`.

        A 404 raises `TMDBNotFound` like every other id-addressed method here.
        """
        url = f"{self._base_url}/movie/{tmdb_id}/release_dates"
        resp = await self._request("GET", url)
        return TMDBReleaseDates.model_validate(resp.json())

    # --- v3 user authorization and the account lists (D-16) ---------------------------------
    #
    # The only endpoints here that act for a *user* rather than for the catalog. They are on
    # this client rather than a second one because they want the same retry policy and the
    # same proxy headers; a flow that uses them builds an interactive client (NEU-2698).

    async def create_request_token(self) -> str:
        """A fresh request token for the approve flow. The user approves it on themoviedb.org;
        `create_session` then exchanges it."""
        url = f"{self._base_url}/authentication/token/new"
        resp = await self._request("GET", url)
        return TMDBRequestToken.model_validate(resp.json()).request_token

    async def create_session(self, request_token: str) -> str:
        """Exchange an **approved** request token for a session id.

        `TMDBAuthRejected` when TMDB refuses the token — not approved, already spent, or
        expired at their end. That is the user's half of the flow failing and is a 400 to the
        caller, which is why it is told apart from the 401 that means *our* API key is dead:
        the second is a deployment fault and must not be reported as "you did not approve"."""
        url = f"{self._base_url}/authentication/session/new"
        try:
            resp = await self._request("POST", url, json={"request_token": request_token})
        except httpx.HTTPStatusError as e:
            if _is_rejected_token(e.response):
                raise TMDBAuthRejected(str(e), request=e.request, response=e.response) from e
            raise
        return TMDBSessionResponse.model_validate(resp.json()).session_id

    async def account(self, session_id: str) -> TMDBAccount:
        """Whose account this session reads — the id the lists below are fetched under."""
        url = f"{self._base_url}/account"
        resp = await self._request("GET", url, params={"session_id": session_id})
        return TMDBAccount.model_validate(resp.json())

    async def account_watchlist_movies(
        self, account_id: int, session_id: str, *, limit: int | None = None
    ) -> list[TMDBMovieSummary]:
        """Every movie on this account's TMDB watchlist, paged."""
        return await self._account_movies(
            f"/account/{account_id}/watchlist/movies", session_id, limit=limit
        )

    async def account_favorite_movies(
        self, account_id: int, session_id: str, *, limit: int | None = None
    ) -> list[TMDBMovieSummary]:
        """Every movie this account has marked favorite, paged."""
        return await self._account_movies(
            f"/account/{account_id}/favorite/movies", session_id, limit=limit
        )

    async def _account_movies(
        self, path: str, session_id: str, *, limit: int | None
    ) -> list[TMDBMovieSummary]:
        """Page through one of the account lists until TMDB runs out of pages, or `limit` rows
        have been collected.

        `limit` is the caller's row cap reaching down into the paging rather than being applied
        to the result, so an account with a five-figure watchlist costs the pages the import
        will actually use instead of every page and then a slice."""
        movies: list[TMDBMovieSummary] = []
        page = 1
        while True:
            resp = await self._request(
                "GET",
                f"{self._base_url}{path}",
                params={"session_id": session_id, "page": page},
            )
            payload = TMDBAccountMoviesResponse.model_validate(resp.json())
            movies.extend(payload.results)
            if limit is not None and len(movies) >= limit:
                return movies[:limit]
            if page >= payload.total_pages or not payload.results:
                return movies
            page += 1

    async def delete_session(self, session_id: str) -> None:
        """Invalidate a session id at TMDB. The last thing an import does, in a `finally`:
        nothing here stores the credential, so this is the only thing that ends it (D-16)."""
        url = f"{self._base_url}/authentication/session"
        await self._request("DELETE", url, json={"session_id": session_id})
