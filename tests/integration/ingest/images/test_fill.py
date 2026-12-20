"""The images pass (NEU-3106, spec §6): what it stores, what it leaves, and how it ends.

TMDB is a respx route that records when each request arrived on a fake clock, and the bucket is
`obstore`'s in-memory store behind the job's own interface. The clock's `sleep` advances the
clock rather than waiting, so pacing, a `Retry-After` and the budget are all exercised without
the suite waiting for any of them.
"""

import httpx
import obstore
import pytest
import respx
from obstore.store import MemoryStore

from upmovies.catalog.models import Collection, Film, Person, ProductionCompany
from upmovies.ingest.images import ImagesResult, ObstoreImageStore, images_detail, run_images_pass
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


async def _run(session_factory, run_id, bucket, clock, *, rate=10, budget=3600.0) -> ImagesResult:
    async with httpx.AsyncClient() as http:
        return await run_images_pass(
            session_factory=session_factory,
            run_id=run_id,
            store=bucket,
            http=http,
            rate_per_second=rate,
            budget_seconds=budget,
            clock=clock,
            sleep=clock.sleep,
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
    assert await bucket.list_keys() == expected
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
    assert len(await bucket.list_keys()) == 3

    second = await _run(session_factory, run_id, bucket, FakeClock(), rate=1, budget=60)

    assert second.coverage_at_start == first.coverage
    assert (second.stored, second.budget_exhausted, second.coverage) == (2, False, 1.0)
    assert len(await bucket.list_keys()) == 5


async def test_a_file_tmdb_does_not_have_is_counted_and_not_retried(
    session, session_factory, run_id, bucket, clock, tmdb
):
    await _catalog(session, person="/gone.jpg")
    tmdb.script["w92/gone.jpg"] = [httpx.Response(404)]

    result = await _run(session_factory, run_id, bucket, clock)

    assert (result.not_found, result.failed, result.stored) == (1, 0, 1)
    assert tmdb.keys_asked().count("w92/gone.jpg") == 1
    assert await bucket.list_keys() == {"w185/gone.jpg"}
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
    assert await bucket.list_keys() == {"w185/p.jpg"}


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
    assert await bucket.list_keys() == {"w185/p.jpg"}


async def test_an_answer_that_is_not_an_image_is_counted_failed_and_not_stored(
    session, session_factory, run_id, bucket, clock, tmdb
):
    await _catalog(session, company="/c.png")
    html = httpx.Response(200, content=b"<html>", headers={"Content-Type": "text/html"})
    tmdb.script["w92/c.png"] = [html]

    result = await _run(session_factory, run_id, bucket, clock)

    assert (result.stored, result.failed) == (1, 1)
    assert tmdb.keys_asked().count("w92/c.png") == 1
    assert await bucket.list_keys() == {"w185/c.png"}


async def test_a_bucket_that_cannot_be_listed_fails_the_pass(
    session, session_factory, run_id, clock, tmdb
):
    class Broken:
        async def list_keys(self) -> set[str]:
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
        wanted=200, stored_at_start=50, stored=30, not_found=2, failed=1, skipped=4,
        budget_exhausted=True,
    )  # fmt: skip

    assert images_detail(result) == (
        "images: wanted 200, stored 30, not found 2, failed 1, skipped 4, "
        "coverage 25.0% -> 40.0%, budget used up"
    )
    result.budget_exhausted = False
    assert images_detail(result).endswith("within budget")
