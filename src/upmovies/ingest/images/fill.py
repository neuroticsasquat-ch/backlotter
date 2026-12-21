"""The images job: store every image the catalog names, ahead of a visitor (NEU-3106, IM-1,
spec §6, ADR-0036).

`python -m upmovies.pipeline_run images` runs this daily on the worker. The image host stores an
image only once somebody has asked for it, so without this job a TMDB outage would still blank
every page nobody has opened.

**A run.** Read every distinct image path from the catalog and expand each to its sizes, list
the bucket, then download what is missing from TMDB and store it under the image host's key and
content type. The bucket is the only record (IM-6): the run that follows one that ran out of
budget carries on from the listing, with no state of its own.

**Renewing** (NEU-3107, IM-3). A stored file is as old as its last write, and the bucket deletes
it at 150 days to keep inside TMDB's 6 months. So after the missing files the run downloads again
every file the catalog still names that is older than `IMAGES_RENEW_AFTER_DAYS`, oldest first, up
to `IMAGES_MAX_RENEWALS_PER_RUN`: the first fill comes due all on one day, and the cap spreads it
over about 8 so it is done before the 135-day check. A file the catalog no longer names is never
renewed and expires on its own (IM-11): nothing here deletes.

**Limits.** Downloads are paced at `IMAGES_RATE_PER_SECOND` across the run, and the run stops
cleanly at `IMAGES_RUN_BUDGET_MINUTES`: a live run holds the worker's deploys. Stopping at the
budget is an ordinary end, not a failure.

**Failures.** A TMDB `404` is counted and skipped. A `429` pauses every download until its
`Retry-After` has passed. Anything else is retried, then counted. A single failure never fails
the run. The run fails if it crashes or cannot list the bucket, and `images_failure` fails it
when it ends with coverage under `IMAGES_MIN_COVERAGE` or with a file the catalog names older
than `IMAGES_MAX_AGE_DAYS` (spec §6.4, IM-7). It judges the state the run leaves, not the day's
downloads: a job that quietly fell behind for weeks would pass the second and fail the first.

**Not `TMDB_IMAGE_BASE`.** The job downloads from TMDB's address as a constant of its own:
`TMDB_IMAGE_BASE` points at the image host after the switch (IM-10), and a job that asked the
image host for its images would only ever ask itself.

The pass does not finalize its run: the status, error and detail belong to whoever opened it,
as with the other passes.
"""

import asyncio
import logging
import math
import time
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx

from upmovies.config import Settings, secret_value
from upmovies.ingest.images.store import ImageStore
from upmovies.ingest.images.wanted import read_wanted
from upmovies.ingest.runs import record_progress
from upmovies.ingest.sweep.phase import Heartbeat, owned_session
from upmovies.ingest.sweep.seeds import SessionFactory

log = logging.getLogger(__name__)

IMAGES_RUN_KIND = "images"
"""This job's own `ingest_run.kind`."""

TMDB_IMAGE_URL = "https://image.tmdb.org/t/p"
"""Where the job downloads from: `tmdb-proxy` forwards only `/3/*`, and `TMDB_IMAGE_BASE` is
us after the switch."""

MAX_ATTEMPTS = 3
"""Tries at one file before it is counted failed. A `429` is not a try: it is a wait."""

RETRY_DELAY_SECONDS = 1.0
"""The pause before a retry, times the attempt number."""

DEFAULT_RETRY_AFTER_SECONDS = 10.0
"""The pause for a `429` that names none we can read."""

MAX_RETRY_AFTER_SECONDS = 600.0
"""The longest pause one `429` is honoured for. The run's heartbeat does not tick while every
worker waits, and `INGEST_STALE_RUN_MINUTES` (30) would cancel a run that sat silent longer. A
request that is sent early gets another `429` and another pause, so capping never costs a ban."""

MAX_WORKERS = 16
"""Downloads in flight at once, at most. The pacer sets the rate; this bounds the sockets."""

_REQUEST_TIMEOUT = httpx.Timeout(30.0)


def validate_images_configuration(settings: Settings) -> None:
    """Refuse to start the `images` mode without the bucket's endpoint and both keys.

    Collects every fault before raising, as the other validators do. A run that began without
    them would open a row, list nothing and fail at the first call, which reads as a bucket
    problem and not a missing setting. No other mode and not the API reads these.
    """
    missing = [
        name
        for name, value in (
            ("IMAGES_S3_ENDPOINT", settings.images_s3_endpoint),
            ("IMAGES_ACCESS_KEY_ID", secret_value(settings.images_access_key_id)),
            ("IMAGES_SECRET_ACCESS_KEY", secret_value(settings.images_secret_access_key)),
        )
        if not value
    ]
    if missing:
        raise ValueError(
            f"the images job needs {', '.join(missing)}: R2's S3 endpoint and a token that "
            "reads and writes the images bucket (spec §6.2)"
        )


@dataclass
class ImagesResult:
    """What one images run did."""

    wanted: int = 0
    """Distinct files the catalog names."""
    stored_at_start: int = 0
    """Of those, how many the bucket already held when the run began."""
    stored: int = 0
    """Files this run downloaded and stored because the bucket lacked them."""
    renewed: int = 0
    """Files this run downloaded again because they were older than the renewal age."""
    not_found: int = 0
    """Files TMDB said it does not have."""
    failed: int = 0
    """Files that still failed after their retries."""
    skipped: int = 0
    """Distinct catalog paths that are not a `.jpg` or `.png` the image host serves."""
    oldest_age_days: float | None = None
    """The age, when the run ended, of the oldest stored file the catalog names. None when it
    names none the bucket holds."""
    budget_exhausted: bool = False
    """The run stopped at its budget with files still to do."""

    @property
    def coverage_at_start(self) -> float:
        """The share of wanted files the bucket held when the run began."""
        return _coverage(self.stored_at_start, self.wanted)

    @property
    def coverage(self) -> float:
        """The share of wanted files stored now. A file TMDB refuses counts against it."""
        return _coverage(self.stored_at_start + self.stored, self.wanted)


def _coverage(stored: int, wanted: int) -> float:
    # Nothing wanted is nothing missing.
    return stored / wanted if wanted else 1.0


def images_detail(result: ImagesResult) -> str:
    """The run's `ingest_run.detail` line."""
    budget = "budget used up" if result.budget_exhausted else "within budget"
    oldest = "none" if result.oldest_age_days is None else f"{result.oldest_age_days:.1f} days"
    return (
        f"images: wanted {result.wanted}, stored {result.stored}, renewed {result.renewed}, "
        f"not found {result.not_found}, failed {result.failed}, skipped {result.skipped}, "
        f"coverage {result.coverage_at_start:.1%} -> {result.coverage:.1%}, "
        f"oldest {oldest}, {budget}"
    )


def images_failure(result: ImagesResult, *, min_coverage: float, max_age_days: float) -> str | None:
    """Why a run that finished must still end `failed`, or None when it is healthy (spec §6.4).

    Two checks, both on where the run left the bucket and neither on what it downloaded: coverage
    under `min_coverage` (0 never fails, which is how the first fill runs before the check is
    switched on), and a file the catalog names older than `max_age_days`. One line, because the
    first line of a run's error is the deadman's message.
    """
    reasons: list[str] = []
    if result.coverage < min_coverage:
        reasons.append(
            f"image coverage {result.coverage:.1%} is under IMAGES_MIN_COVERAGE {min_coverage:.1%}"
        )
    if result.oldest_age_days is not None and result.oldest_age_days > max_age_days:
        reasons.append(
            f"a file the catalog names is {result.oldest_age_days:.1f} days old, "
            f"over IMAGES_MAX_AGE_DAYS {max_age_days}"
        )
    return "; ".join(reasons) or None


class _Pacer:
    """Spaces the starts of downloads `1 / rate` seconds apart across every worker, and holds
    them all off when TMDB asks us to wait.

    A worker that is handed a slot sleeps until it, so the rate is a ceiling however many are
    in flight. `pause_until` moves the next slot out, which is what makes a `Retry-After` apply
    to the whole run and not to the one file that met it.
    """

    def __init__(
        self,
        rate_per_second: float,
        clock: Callable[[], float],
        sleep: Callable[[float], Awaitable[None]],
    ) -> None:
        self._interval = 1.0 / rate_per_second
        self._clock = clock
        self._sleep = sleep
        self._next = clock()

    async def wait(self, deadline: float) -> bool:
        """Wait for the next slot. False, without sleeping, when the slot is at or past
        `deadline`: a pause longer than the budget must not outlast it."""
        now = self._clock()
        slot = max(self._next, now)
        if slot >= deadline:
            return False
        self._next = slot + self._interval
        if slot > now:
            await self._sleep(slot - now)
        return True

    def pause_until(self, moment: float) -> None:
        self._next = max(self._next, moment)


def _retry_after(response: httpx.Response) -> float:
    """The seconds a `429` asks us to wait: a whole number, or the default when it is anything
    else (an HTTP date, which TMDB does not send, or nothing)."""
    raw = response.headers.get("Retry-After", "").strip()
    if raw.isdigit():
        return min(float(raw), MAX_RETRY_AFTER_SECONDS)
    return DEFAULT_RETRY_AFTER_SECONDS


@dataclass(frozen=True)
class _Download:
    """One file to fetch: a missing one, or a stored one being renewed."""

    key: str
    renewing: bool


class _Outcome:
    STORED = "stored"
    NOT_FOUND = "not_found"
    FAILED = "failed"
    OUT_OF_BUDGET = "out_of_budget"


@dataclass
class _Fill:
    """One run's downloading: the shared pacer, deadline and tally the workers act on."""

    store: ImageStore
    http: httpx.AsyncClient
    pacer: _Pacer
    clock: Callable[[], float]
    sleep: Callable[[float], Awaitable[None]]
    deadline: float
    result: ImagesResult
    heartbeat: Heartbeat
    now: Callable[[], datetime]
    modified: dict[str, datetime]
    """When each file was last written, kept current as the run writes, so the run can say how
    old its files are now without listing the bucket again."""

    async def worker(self, pending: Iterator[_Download]) -> None:
        while True:
            download = next(pending, None)
            if download is None:
                return
            if self.clock() >= self.deadline:
                self.result.budget_exhausted = True
                return
            await self.heartbeat.tick()
            outcome = await self._one(download.key)
            if outcome == _Outcome.OUT_OF_BUDGET:
                self.result.budget_exhausted = True
                return
            if outcome == _Outcome.STORED:
                self.modified[download.key] = self.now()
                if download.renewing:
                    self.result.renewed += 1
                else:
                    self.result.stored += 1
            elif outcome == _Outcome.NOT_FOUND:
                self.result.not_found += 1
            else:
                self.result.failed += 1

    async def _one(self, key: str) -> str:
        """Download one file and store it. Retries a failure; waits out a `429`."""
        attempts = 0
        while True:
            if not await self.pacer.wait(self.deadline):
                return _Outcome.OUT_OF_BUDGET
            try:
                response = await self.http.get(f"{TMDB_IMAGE_URL}/{key}")
                if response.status_code == 404:
                    return _Outcome.NOT_FOUND
                if response.status_code == 429:
                    wait = _retry_after(response)
                    log.warning("images: TMDB asked for %.0fs; pausing every download", wait)
                    self.pacer.pause_until(self.clock() + wait)
                    continue
                content_type = response.headers.get("Content-Type", "")
                if response.status_code == 200 and not content_type.startswith("image/"):
                    # An answer that is not an image is not stored, as the image host does not
                    # store it; asking again would get the same answer.
                    log.warning("images: %s answered %r, not an image", key, content_type)
                    return _Outcome.FAILED
                if response.status_code != 200:
                    raise httpx.HTTPStatusError(
                        f"TMDB answered {response.status_code}",
                        request=response.request,
                        response=response,
                    )
                await self.store.put(key, response.content, content_type)
                return _Outcome.STORED
            except Exception as e:
                attempts += 1
                if attempts >= MAX_ATTEMPTS:
                    log.warning("images: %s failed after %d tries: %s", key, attempts, e)
                    return _Outcome.FAILED
                log.info("images: %s failed (%s); retrying", key, e)
                await self.sleep(RETRY_DELAY_SECONDS * attempts)


async def run_images_pass(
    *,
    session_factory: SessionFactory,
    run_id: UUID,
    store: ImageStore,
    http: httpx.AsyncClient,
    rate_per_second: int,
    budget_seconds: float,
    renew_after_days: float,
    max_renewals: int,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> ImagesResult:
    """Store what the catalog names and the bucket lacks, then renew what has aged, until done
    or out of budget.

    Contract with the other passes: one session per read, `record_progress` against the run id,
    and **no** `finalize_run`: the judgement in `images_failure` is the caller's too. The clock,
    the sleep and the wall-clock `now` are parameters so a test can run the budget, the pacing
    and a file's age without waiting for them.
    """
    deadline = clock() + budget_seconds
    result = ImagesResult()
    heartbeat = Heartbeat(session_factory, run_id)

    async with owned_session(session_factory) as s:
        wanted = await read_wanted(s)
    result.wanted = len(wanted.keys)
    result.skipped = wanted.skipped
    await heartbeat.tick()

    # A bucket that cannot be listed fails the run: nothing below could say what is missing.
    modified = await store.list_files()
    missing = sorted(wanted.keys - modified.keys())
    result.stored_at_start = result.wanted - len(missing)
    # Oldest first, so a run that cannot renew them all (the cap, the budget) leaves the
    # youngest, which have the most time left. Only files the catalog still names: a replaced
    # image is left to expire (IM-11).
    renewal_age = timedelta(days=renew_after_days)
    started = now()
    due = sorted(
        (key for key in wanted.keys & modified.keys() if started - modified[key] >= renewal_age),
        key=lambda key: (modified[key], key),
    )[:max_renewals]
    log.info(
        "images: %d wanted, %d stored, %d to fetch, %d to renew, %d path(s) skipped",
        result.wanted,
        result.stored_at_start,
        len(missing),
        len(due),
        result.skipped,
    )

    fill = _Fill(
        store=store,
        http=http,
        pacer=_Pacer(rate_per_second, clock, sleep),
        clock=clock,
        sleep=sleep,
        deadline=deadline,
        result=result,
        heartbeat=heartbeat,
        now=now,
        modified=modified,
    )
    # Storing what is missing comes first: a file a reader can see blank outranks one that is
    # merely getting old.
    pending = iter(
        [_Download(key, renewing=False) for key in missing]
        + [_Download(key, renewing=True) for key in due]
    )
    workers = min(MAX_WORKERS, max(1, math.ceil(rate_per_second)))
    await asyncio.gather(*(fill.worker(pending) for _ in range(workers)))

    ended = now()
    ages = [
        (ended - modified[key]).total_seconds() / 86400 for key in wanted.keys & modified.keys()
    ]
    result.oldest_age_days = max(ages, default=None)

    async with owned_session(session_factory) as s:
        await record_progress(
            s,
            run_id,
            processed_delta=result.stored + result.renewed,
            failed_delta=result.failed,
        )
        await s.commit()
    log.info("%s", images_detail(result))
    return result


def http_client() -> httpx.AsyncClient:
    """The client the job downloads with: TMDB's image address, a timeout, no cookies."""
    return httpx.AsyncClient(timeout=_REQUEST_TIMEOUT, follow_redirects=True)
