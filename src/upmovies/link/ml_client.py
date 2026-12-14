"""The link stage's client for the inference service (NEU-3047, spec D-3047.1, D-3047.6).

The service (`ml/`, `ml_serve`) holds the trained pre-model steps of `identity>cluster-news`:
the news-value classifier, the film-title tagger and the candidate ranker. The app never
imports an ML library; it sends `premodel.story_row` rows and obeys the answer. The cut-off
and k travel with the models in the service's manifest, so the app holds neither.

**A failure is loud.** A call gets `timeout` seconds and `attempts` tries with doubling backoff
(20 s, then 40 s), which covers the service restarting and loading its models. After that
`MLServiceError` is raised and the link batch fails as it does when the link model is down: its
stories stay `pending` and the next run retries them inside the recency window. **A client
that has exhausted its attempts once stays down** for the rest of its run: every later call
raises at once, so a hung service fails each remaining batch in no time rather than in
minutes. There is no fallback to `today`'s path and no path
that skips the pre-model steps. A 4xx is not retried: the request is wrong, and asking again
cannot fix it.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from types import TracebackType
from typing import Any, Self

import httpx

log = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 60.0
DEFAULT_ATTEMPTS = 3
DEFAULT_BACKOFF = 20.0


class MLServiceError(RuntimeError):
    """The service could not answer: unreachable, failing, or refusing the request."""


@dataclass(frozen=True)
class StoryScore:
    """The service's answer for one story: its news-value score, whether the classifier
    rejects it, the tagger's spans, and the ranker's top k films, best first."""

    news_score: float
    rejected: bool
    spans: tuple[str, ...] = ()
    film_ids: tuple[str, ...] = ()
    scores: tuple[float, ...] = ()


@dataclass(frozen=True)
class ScoreReply:
    stories: Mapping[str, StoryScore]
    cpu_seconds: float = 0.0


class MLServiceClient:
    """One client per run, over one connection pool."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        attempts: int = DEFAULT_ATTEMPTS,
        backoff: float = DEFAULT_BACKOFF,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._attempts = max(1, attempts)
        self._backoff = backoff
        self._sleep = sleep
        self._client: httpx.AsyncClient | None = None
        self._down: MLServiceError | None = None

    async def __aenter__(self) -> Self:
        self._client = httpx.AsyncClient(base_url=self._base_url, timeout=self._timeout)
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def score(self, day: date, rows: Sequence[Mapping[str, Any]]) -> ScoreReply:
        """Score one link batch's stories, judged on `day`. Every story sent is answered, or
        `MLServiceError` is raised."""
        if not rows:
            return ScoreReply(stories={})
        body = await self._request(
            "POST", "/score", json={"day": day.isoformat(), "stories": list(rows)}
        )
        try:
            stories = {
                str(s["id"]): StoryScore(
                    news_score=float(s["news_score"]),
                    rejected=bool(s["rejected"]),
                    spans=tuple(s.get("spans") or ()),
                    film_ids=tuple(str(f) for f in s.get("film_ids") or ()),
                    scores=tuple(float(x) for x in s.get("scores") or ()),
                )
                for s in body["stories"]
            }
        except (KeyError, TypeError, ValueError) as e:
            raise MLServiceError(f"the inference service's answer is malformed: {e}") from e
        missing = {str(r["id"]) for r in rows} - set(stories)
        if missing:
            raise MLServiceError(f"the inference service left {len(missing)} stories unanswered")
        return ScoreReply(stories=stories, cpu_seconds=float(body.get("cpu_seconds") or 0.0))

    async def health(self) -> dict[str, Any]:
        """The service's `/health`: each model's name and SHA-256, its load time and memory."""
        return await self._request("GET", "/health")

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        if self._client is None:
            raise RuntimeError("MLServiceClient is used outside its `async with`")
        if self._down is not None:
            raise MLServiceError(f"the inference service is down this run: {self._down}")
        last: Exception | None = None
        for attempt in range(1, self._attempts + 1):
            try:
                response = await self._client.request(method, path, **kwargs)
            except httpx.HTTPError as e:
                last = e
            else:
                if response.status_code < 400:
                    return response.json()
                if response.status_code < 500:
                    raise MLServiceError(
                        f"the inference service refused {method} {path}: "
                        f"{response.status_code} {response.text[:200]}"
                    )
                last = MLServiceError(f"{method} {path} answered {response.status_code}")
            if attempt < self._attempts:
                delay = self._backoff * 2 ** (attempt - 1)
                log.warning(
                    "inference service %s %s failed (attempt %d of %d): %s; retrying in %.0fs",
                    method,
                    path,
                    attempt,
                    self._attempts,
                    last,
                    delay,
                )
                await self._sleep(delay)
        self._down = MLServiceError(
            f"the inference service failed {method} {path} {self._attempts} times: {last}"
        )
        raise self._down from last
