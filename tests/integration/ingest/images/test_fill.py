"""The images pass (NEU-3106, spec §6): what it stores, what it leaves, and how it ends.

TMDB is a respx route that records when each request arrived on a fake clock, and the bucket is
`obstore`'s in-memory store behind the job's own interface. The clock's `sleep` advances the
clock rather than waiting, so pacing, a `Retry-After` and the budget are all exercised without
the suite waiting for any of them.
"""

from datetime import UTC, datetime, timedelta

import httpx
import obstore
import pytest
import respx
from obstore.store import MemoryStore

from upmovies.catalog.models import Collection, Film, Person, ProductionCompany
from upmovies.ingest.images import (
    ImagesResult,
    ObstoreImageStore,
    images_detail,
    images_failure,
    run_images_pass,
)
from upmovies.ingest.images.fill import (
    DEFAULT_RETRY_AFTER_SECONDS,
    MAX_ATTEMPTS,
    MAX_RETRY_AFTER_SECONDS,
    TMDB_IMAGE_URL,
    _Pacer,
)
from upmovies.ingest.runs import create_run

FILM_SIZES = ("w92", "w154", "w185", "w342", "w780")
PERSON_SIZES = ("w92", "w185")
COMPANY_SIZES = ("w92", "w185")
COLLECTION_SIZES = ("w92", "w185", "w342")


class FakeClock:
    """A monotonic clock that only moves when something sleeps."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


class FakeTmdb:
    """TMDB's image address. Every file is a small image unless a script says otherwise: a
    key's script is the responses it gives in order, then the default."""

    def __init__(self, clock: FakeClock) -> None:
        self._clock = clock
        self.calls: list[tuple[float, str]] = []
        self.script: dict[str, list[httpx.Response | Exception]] = {}

    def keys_asked(self) -> list[str]:
        return [key for _, key in self.calls]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        key = request.url.path.removeprefix("/t/p/")
        self.calls.append((self._clock.now, key))
        scripted = self.script.get(key)
        if scripted:
            step = scripted.pop(0)
            if isinstance(step, Exception):
                raise step
            return step
        kind = "png" if key.endswith(".png") else "jpeg"
        return httpx.Response(
            200, content=f"image:{key}".encode(), headers={"Content-Type": f"image/{kind}"}
        )


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def tmdb(clock):
    fake = FakeTmdb(clock)
    with respx.mock(assert_all_called=False) as router:
        router.get(url__startswith=f"{TMDB_IMAGE_URL}/").mock(side_effect=fake)
        yield fake


@pytest.fixture
def memory() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def bucket(memory) -> ObstoreImageStore:
    return ObstoreImageStore(memory)


@pytest.fixture
async def run_id(session):
    rid = await create_run(session, kind="images")
    await session.commit()
    return rid


async def _catalog(
    session,
    *,
    film: str | None = None,
    person: str | None = None,
    company: str | None = None,
    collection: str | None = None,
) -> None:
    session.add(Film(tmdb_id=1, title="A Film", poster_path=film))
    session.add(Person(id=1, name="A Person", profile_path=person))
    session.add(ProductionCompany(id=1, name="A Studio", logo_path=company))
    session.add(Collection(id=1, name="A Franchise", poster_path=collection))
    await session.commit()


async def _run(
    session_factory,
    run_id,
    bucket,
    clock,
    *,
    rate=10,
    budget=3600.0,
    renew_after_days=120,
    max_renewals=20000,
    now=None,
) -> ImagesResult:
    async with httpx.AsyncClient() as http:
        return await run_images_pass(
            session_factory=session_factory,
            run_id=run_id,
            store=bucket,
            http=http,
            rate_per_second=rate,
            budget_seconds=budget,
            renew_after_days=renew_after_days,
            max_renewals=max_renewals,
            clock=clock,
            sleep=clock.sleep,
            **({"now": now} if now else {}),
        )


async def test_every_size_of_every_path_the_catalog_names_is_stored(
    session, session_factory, run_id, bucket, memory, clock, tmdb
):
    await _catalog(session, film="/f.jpg", person="/p.jpg", company="/c.png", collection="/k.jpg")

    result = await _run(session_factory, run_id, bucket, clock)

    expected = (
        {f"{size}/f.jpg" for size in FILM_SIZES}
        | {f"{size}/p.jpg" for size in PERSON_SIZES}
        | {f"{size}/c.png" for size in COMPANY_SIZES}
        | {f"{size}/k.jpg" for size in COLLECTION_SIZES}
    )
    assert set(await bucket.list_files()) == expected
    assert (result.wanted, result.stored, result.coverage) == (12, 12, 1.0)
    assert (result.not_found, result.failed, result.skipped) == (0, 0, 0)
    assert result.budget_exhausted is False


async def test_a_file_is_stored_as_the_image_host_stores_it(
    session, session_factory, run_id, bucket, memory, clock, tmdb
):
    """Same key and the content type TMDB sent, so the host answers it `STORED`."""
    await _catalog(session, person="/p.jpg", company="/c.png")

    await _run(session_factory, run_id, bucket, clock)

    photo = await obstore.get_async(memory, "w185/p.jpg")
    logo = await obstore.get_async(memory, "w185/c.png")
    assert photo.attributes == {"Content-Type": "image/jpeg"}
    assert bytes(await photo.bytes_async()) == b"image:w185/p.jpg"
    assert logo.attributes == {"Content-Type": "image/png"}


async def test_a_path_two_tables_share_is_fetched_once_per_size(
    session, session_factory, run_id, bucket, clock, tmdb
):
    await _catalog(session, person="/same.jpg", company="/same.jpg")

    result = await _run(session_factory, run_id, bucket, clock)

    assert result.wanted == 2
    assert sorted(tmdb.keys_asked()) == ["w185/same.jpg", "w92/same.jpg"]


async def test_a_path_for_another_extension_is_skipped_and_counted_once(
    session, session_factory, run_id, bucket, clock, tmdb
):
    await _catalog(session, film="/poster.webp", company="/poster.webp", person="/ok.jpg")
    session.add(Person(id=2, name="Odd", profile_path="/not a path.jpg"))
    session.add(Person(id=3, name="Newline", profile_path="/ok2.jpg\n"))
    await session.commit()

    result = await _run(session_factory, run_id, bucket, clock)

    assert result.skipped == 3
    assert result.wanted == len(PERSON_SIZES)
    assert set(tmdb.keys_asked()) == {"w92/ok.jpg", "w185/ok.jpg"}


async def test_what_the_bucket_holds_is_not_fetched_again(
    session, session_factory, run_id, bucket, clock, tmdb
):
    await _catalog(session, person="/p.jpg")
    await bucket.put("w92/p.jpg", b"already here", "image/jpeg")

    result = await _run(session_factory, run_id, bucket, clock)

    assert tmdb.keys_asked() == ["w185/p.jpg"]
    assert (result.stored, result.coverage_at_start, result.coverage) == (1, 0.5, 1.0)


async def test_a_catalog_with_no_images_wants_nothing_and_is_fully_covered(
    session, session_factory, run_id, bucket, clock, tmdb
):
    await _catalog(session)

    result = await _run(session_factory, run_id, bucket, clock)

    assert (result.wanted, result.stored, result.coverage) == (0, 0, 1.0)
    assert tmdb.calls == []


async def test_a_run_out_of_budget_stops_cleanly_and_the_next_carries_on(
    session, session_factory, run_id, bucket, clock, tmdb
):
    """One download a second against 2.5 seconds: three slots (0, 1, 2) and the fourth is past
    the deadline. The next run starts where the bucket left off, so its starting coverage is the
    first run's final one."""
    await _catalog(session, film="/f.jpg")

    first = await _run(session_factory, run_id, bucket, clock, rate=1, budget=2.5)

    assert (first.stored, first.budget_exhausted) == (3, True)
    assert first.coverage == pytest.approx(3 / 5)
    assert len(set(await bucket.list_files())) == 3

    second = await _run(session_factory, run_id, bucket, FakeClock(), rate=1, budget=60)

    assert second.coverage_at_start == first.coverage
    assert (second.stored, second.budget_exhausted, second.coverage) == (2, False, 1.0)
    assert len(set(await bucket.list_files())) == 5


async def test_a_file_tmdb_does_not_have_is_counted_and_not_retried(
    session, session_factory, run_id, bucket, clock, tmdb
):
    await _catalog(session, person="/gone.jpg")
    tmdb.script["w92/gone.jpg"] = [httpx.Response(404)]

    result = await _run(session_factory, run_id, bucket, clock)

    assert (result.not_found, result.failed, result.stored) == (1, 0, 1)
    assert tmdb.keys_asked().count("w92/gone.jpg") == 1
    assert set(await bucket.list_files()) == {"w185/gone.jpg"}
    assert result.coverage == 0.5


async def test_a_429_holds_the_downloads_until_its_retry_after_has_passed(
    session, session_factory, run_id, bucket, clock, tmdb
):
    await _catalog(session, person="/p.jpg")
    tmdb.script["w185/p.jpg"] = [httpx.Response(429, headers={"Retry-After": "7"})]

    result = await _run(session_factory, run_id, bucket, clock, rate=1)

    assert (result.stored, result.failed) == (2, 0)
    rejected_at, retried_at = [at for at, key in tmdb.calls if key == "w185/p.jpg"]
    assert retried_at >= rejected_at + 7


async def test_a_429_without_a_readable_retry_after_waits_the_default(
    session, session_factory, run_id, bucket, clock, tmdb
):
    await _catalog(session, person="/p.jpg")
    tmdb.script["w92/p.jpg"] = [httpx.Response(429, headers={"Retry-After": "tomorrow"})]

    await _run(session_factory, run_id, bucket, clock, rate=1)

    first, second = [at for at, key in tmdb.calls if key == "w92/p.jpg"]
    assert second - first >= DEFAULT_RETRY_AFTER_SECONDS


async def test_a_retry_after_past_the_budget_ends_the_run_at_its_budget(
    session, session_factory, run_id, bucket, clock, tmdb
):
    await _catalog(session, person="/p.jpg")
    tmdb.script["w92/p.jpg"] = [httpx.Response(429, headers={"Retry-After": "600"})]

    result = await _run(session_factory, run_id, bucket, clock, rate=1, budget=60)

    # The file ahead of the 429 is stored; the one that met it waits past the deadline.
    assert (result.stored, result.failed, result.budget_exhausted) == (1, 0, True)
    assert set(await bucket.list_files()) == {"w185/p.jpg"}


async def test_a_failure_is_retried_and_a_file_that_recovers_is_stored(
    session, session_factory, run_id, bucket, clock, tmdb
):
    await _catalog(session, person="/p.jpg")
    tmdb.script["w92/p.jpg"] = [httpx.Response(503), httpx.ConnectError("reset")]

    result = await _run(session_factory, run_id, bucket, clock)

    assert (result.stored, result.failed) == (2, 0)
    assert tmdb.keys_asked().count("w92/p.jpg") == MAX_ATTEMPTS


async def test_a_file_that_keeps_failing_is_counted_failed_and_the_rest_still_go(
    session, session_factory, run_id, bucket, clock, tmdb
):
    await _catalog(session, person="/p.jpg")
    tmdb.script["w92/p.jpg"] = [httpx.Response(500)] * MAX_ATTEMPTS

    result = await _run(session_factory, run_id, bucket, clock)

    assert (result.stored, result.failed) == (1, 1)
    assert set(await bucket.list_files()) == {"w185/p.jpg"}


async def test_an_answer_that_is_not_an_image_is_counted_failed_and_not_stored(
    session, session_factory, run_id, bucket, clock, tmdb
):
    await _catalog(session, company="/c.png")
    html = httpx.Response(200, content=b"<html>", headers={"Content-Type": "text/html"})
    tmdb.script["w92/c.png"] = [html]

    result = await _run(session_factory, run_id, bucket, clock)

    assert (result.stored, result.failed) == (1, 1)
    assert tmdb.keys_asked().count("w92/c.png") == 1
    assert set(await bucket.list_files()) == {"w185/c.png"}


async def test_a_bucket_that_cannot_be_listed_fails_the_pass(
    session, session_factory, run_id, clock, tmdb
):
    class Broken:
        async def list_files(self) -> dict[str, datetime]:
            raise OSError("bucket unreachable")

        async def put(self, key: str, data: bytes, content_type: str) -> None:
            raise AssertionError("nothing may be stored when the bucket cannot be listed")

    await _catalog(session, person="/p.jpg")

    with pytest.raises(OSError, match="bucket unreachable"):
        await _run(session_factory, run_id, Broken(), clock)
    assert tmdb.calls == []


async def test_the_pacer_holds_every_caller_off_after_a_pause():
    clock = FakeClock()
    pacer = _Pacer(10, clock, clock.sleep)
    pacer.pause_until(5.0)

    assert await pacer.wait(100.0) is True
    after_first = clock.now
    assert await pacer.wait(100.0) is True

    assert after_first == 5.0
    assert clock.now == pytest.approx(5.1)


async def test_the_pacer_does_not_sleep_past_the_deadline():
    clock = FakeClock()
    pacer = _Pacer(10, clock, clock.sleep)
    pacer.pause_until(500.0)

    assert await pacer.wait(60.0) is False
    assert clock.now == 0.0


async def test_a_retry_after_longer_than_the_cap_is_honoured_up_to_the_cap(
    session, session_factory, run_id, bucket, clock, tmdb
):
    await _catalog(session, person="/p.jpg")
    tmdb.script["w92/p.jpg"] = [httpx.Response(429, headers={"Retry-After": "86400"})]

    result = await _run(session_factory, run_id, bucket, clock, rate=1)

    first, second = [at for at, key in tmdb.calls if key == "w92/p.jpg"]
    assert second - first == MAX_RETRY_AFTER_SECONDS
    assert (result.stored, result.failed) == (2, 0)


def test_the_detail_line_gives_the_counts_and_whether_the_budget_ran_out():
    result = ImagesResult(
        wanted=200, stored_at_start=50, stored=30, renewed=7, not_found=2, failed=1, skipped=4,
        oldest_age_days=12.34, budget_exhausted=True,
    )  # fmt: skip

    assert images_detail(result) == (
        "images: wanted 200, stored 30, renewed 7, not found 2, failed 1, skipped 4, "
        "coverage 25.0% -> 40.0%, oldest 12.3 days, budget used up"
    )
    result.budget_exhausted = False
    assert images_detail(result).endswith("within budget")


def test_the_detail_line_says_none_when_no_stored_file_is_named():
    assert "oldest none," in images_detail(ImagesResult())


# --- renewing, and the age it reports (NEU-3107, IM-3, spec §6.3 step 3) ---

WALL = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


class AgeingStore:
    """A bucket whose files have ages we choose. `ObstoreImageStore` stamps every write with
    the real clock, which a test cannot set, so the renewal tests keep their own."""

    def __init__(self) -> None:
        self.modified: dict[str, datetime] = {}

    def age(self, key: str, days: float) -> None:
        self.modified[key] = WALL - timedelta(days=days)

    async def list_files(self) -> dict[str, datetime]:
        return dict(self.modified)

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        self.modified[key] = WALL


def _wall() -> datetime:
    return WALL


async def _run_ageing(session_factory, run_id, store, clock, **kwargs) -> ImagesResult:
    return await _run(session_factory, run_id, store, clock, now=_wall, **kwargs)


async def test_the_oldest_files_are_renewed_first_up_to_the_cap(
    session, session_factory, run_id, clock, tmdb
):
    await _catalog(session, film="/f.jpg")
    store = AgeingStore()
    for size, days in (("w92", 130), ("w154", 125), ("w185", 140), ("w342", 121), ("w780", 119)):
        store.age(f"{size}/f.jpg", days)

    result = await _run_ageing(session_factory, run_id, store, clock, rate=1, max_renewals=3)

    assert tmdb.keys_asked() == ["w185/f.jpg", "w92/f.jpg", "w154/f.jpg"]
    assert (result.renewed, result.stored, result.coverage) == (3, 0, 1.0)
    # The two it left are the youngest, and still the same age.
    assert store.modified["w342/f.jpg"] == WALL - timedelta(days=121)
    assert store.modified["w185/f.jpg"] == WALL


async def test_a_file_younger_than_the_renewal_age_is_left_alone(
    session, session_factory, run_id, clock, tmdb
):
    await _catalog(session, person="/p.jpg")
    store = AgeingStore()
    store.age("w92/p.jpg", 119.9)
    store.age("w185/p.jpg", 120)

    result = await _run_ageing(session_factory, run_id, store, clock)

    assert tmdb.keys_asked() == ["w185/p.jpg"]
    assert result.renewed == 1


async def test_what_is_missing_is_stored_before_anything_is_renewed(
    session, session_factory, run_id, clock, tmdb
):
    await _catalog(session, person="/p.jpg")
    store = AgeingStore()
    store.age("w185/p.jpg", 130)

    result = await _run_ageing(session_factory, run_id, store, clock, rate=1)

    assert tmdb.keys_asked() == ["w92/p.jpg", "w185/p.jpg"]
    assert (result.stored, result.renewed) == (1, 1)


async def test_the_cap_does_not_limit_what_is_stored(session, session_factory, run_id, clock, tmdb):
    await _catalog(session, person="/p.jpg", company="/c.png")
    store = AgeingStore()
    store.age("w92/p.jpg", 130)
    store.age("w185/p.jpg", 130)

    result = await _run_ageing(session_factory, run_id, store, clock, max_renewals=0)

    assert (result.stored, result.renewed) == (2, 0)
    assert result.oldest_age_days == pytest.approx(130)


async def test_an_image_the_catalog_no_longer_names_is_never_renewed(
    session, session_factory, run_id, clock, tmdb
):
    """A replaced poster is left to expire (IM-11): nothing renews it, nothing deletes it, and
    its age is not the run's to judge."""
    await _catalog(session, person="/new.jpg")
    store = AgeingStore()
    store.age("w92/new.jpg", 10)
    store.age("w185/new.jpg", 10)
    store.age("w92/old.jpg", 149)
    store.age("w185/old.jpg", 149)

    result = await _run_ageing(session_factory, run_id, store, clock)

    assert tmdb.calls == []
    assert result.renewed == 0
    assert result.oldest_age_days == pytest.approx(10)
    assert store.modified["w92/old.jpg"] == WALL - timedelta(days=149)


async def test_a_file_tmdb_no_longer_has_is_counted_and_keeps_its_age(
    session, session_factory, run_id, clock, tmdb
):
    await _catalog(session, person="/p.jpg")
    store = AgeingStore()
    store.age("w92/p.jpg", 130)
    store.age("w185/p.jpg", 130)
    tmdb.script["w92/p.jpg"] = [httpx.Response(404)]

    result = await _run_ageing(session_factory, run_id, store, clock)

    assert (result.renewed, result.not_found) == (1, 1)
    assert result.oldest_age_days == pytest.approx(130)


async def test_the_oldest_age_is_that_of_the_oldest_file_the_run_leaves(
    session, session_factory, run_id, clock, tmdb
):
    await _catalog(session, person="/p.jpg")
    store = AgeingStore()
    store.age("w92/p.jpg", 30)
    store.age("w185/p.jpg", 80)

    result = await _run_ageing(session_factory, run_id, store, clock)

    assert result.oldest_age_days == pytest.approx(80)
    assert result.renewed == 0


async def test_renewing_makes_a_file_new(session, session_factory, run_id, clock, tmdb):
    await _catalog(session, person="/p.jpg")
    store = AgeingStore()
    store.age("w92/p.jpg", 130)
    store.age("w185/p.jpg", 20)

    result = await _run_ageing(session_factory, run_id, store, clock)

    assert result.oldest_age_days == pytest.approx(20)


async def test_a_run_out_of_budget_leaves_the_renewals_it_did_not_reach(
    session, session_factory, run_id, clock, tmdb
):
    await _catalog(session, film="/f.jpg")
    store = AgeingStore()
    for size, days in (("w92", 140), ("w154", 130), ("w185", 125), ("w342", 122), ("w780", 121)):
        store.age(f"{size}/f.jpg", days)

    result = await _run_ageing(session_factory, run_id, store, clock, rate=1, budget=2.5)

    assert (result.renewed, result.budget_exhausted) == (3, True)
    assert result.oldest_age_days == pytest.approx(122)


async def test_a_catalog_with_no_stored_file_has_no_oldest_age(
    session, session_factory, run_id, clock, tmdb
):
    await _catalog(session, person="/p.jpg")
    tmdb.script["w92/p.jpg"] = [httpx.Response(404)]
    tmdb.script["w185/p.jpg"] = [httpx.Response(404)]

    result = await _run_ageing(session_factory, run_id, AgeingStore(), clock)

    assert result.oldest_age_days is None


# --- when a run fails (NEU-3107, spec §6.4) ---


def _result(**kwargs) -> ImagesResult:
    return ImagesResult(wanted=100, stored_at_start=100, **kwargs)


def test_a_healthy_run_has_no_failure():
    assert (
        images_failure(_result(oldest_age_days=134.9), min_coverage=0.99, max_age_days=135) is None
    )


def test_coverage_under_the_minimum_fails_the_run():
    result = ImagesResult(wanted=100, stored_at_start=90, stored=5, oldest_age_days=3)

    reason = images_failure(result, min_coverage=0.99, max_age_days=135)

    assert reason == "image coverage 95.0% is under IMAGES_MIN_COVERAGE 99.0%"


def test_coverage_at_the_minimum_passes_and_a_minimum_of_zero_never_fails():
    at = ImagesResult(wanted=100, stored_at_start=99)
    nothing_stored = ImagesResult(wanted=100)

    assert images_failure(at, min_coverage=0.99, max_age_days=135) is None
    assert images_failure(nothing_stored, min_coverage=0, max_age_days=135) is None


def test_a_minimum_above_one_fails_even_a_full_catalog():
    assert images_failure(_result(), min_coverage=1.01, max_age_days=135) is not None


def test_a_file_older_than_the_maximum_fails_the_run():
    reason = images_failure(_result(oldest_age_days=136.2), min_coverage=0, max_age_days=135)

    assert reason == "a file the catalog names is 136.2 days old, over IMAGES_MAX_AGE_DAYS 135"


def test_both_failures_are_reported_on_one_line():
    result = ImagesResult(wanted=100, stored_at_start=50, oldest_age_days=140)

    reason = images_failure(result, min_coverage=0.99, max_age_days=135)

    assert reason is not None
    assert "\n" not in reason
    assert "IMAGES_MIN_COVERAGE" in reason and "IMAGES_MAX_AGE_DAYS" in reason
