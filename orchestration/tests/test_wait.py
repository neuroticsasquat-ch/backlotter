"""The wait (project spec §4.10), against Prefect's in-process test server."""

import functools
import logging
import uuid
from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, datetime, timedelta

import pytest
from prefect import get_client
from prefect.client.schemas.objects import FlowRun, State, StateType
from prefect.states import Cancelled, Completed, Crashed, Failed, Pending, Running, Scheduled

from flows import jobs, wait
from flows.deployments import BY_FLOW
from flows.wait import MAX_WAIT_SECONDS, POLL_SECONDS, flows_in_flight, wait_for_upstream

SWEEP = "backlotter-sweep"
DAILY = BY_FLOW["backlotter-daily"]

MakeRun = Callable[[State], FlowRun]


class FakeRunner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str], **kwargs: object) -> State:
        self.calls.append(argv)
        return State(type=StateType.COMPLETED)


class FakeClock:
    """A monotonic clock that only moves when the wait sleeps."""

    def __init__(self, on_sleep: Callable[[], None] | None = None) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []
        self.on_sleep = on_sleep

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds
        if self.on_sleep is not None:
            self.on_sleep()


class RecordingReader:
    """Answers each read with the next of `outcomes`, then with nothing in flight."""

    def __init__(self, *outcomes: set[str] | Exception) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.outcomes = list(outcomes)

    def __call__(self, flow_names: Iterable[str]) -> set[str]:
        self.calls.append(tuple(flow_names))
        outcome = self.outcomes.pop(0) if self.outcomes else set()
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch) -> FakeRunner:
    fake = FakeRunner()
    monkeypatch.setattr(jobs, "run_command", fake)
    return fake


@pytest.fixture
def upstream_run() -> Iterator[MakeRun]:
    """Make a run of the sweep in a given state; delete it after the test.

    The server lives for the whole session, so a run left in flight would hold every
    later test's daily job.
    """
    made: list[uuid.UUID] = []

    def make(state: State) -> FlowRun:
        with get_client(sync_client=True) as client:
            flow_run = client.create_flow_run(jobs.backlotter_sweep, state=state)
        made.append(flow_run.id)
        return flow_run

    yield make
    with get_client(sync_client=True) as client:
        for flow_run_id in made:
            client.delete_flow_run(flow_run_id)


def _set_state(flow_run: FlowRun, state: State) -> None:
    with get_client(sync_client=True) as client:
        client.set_flow_run_state(flow_run.id, state, force=True)


def _waiting_with(monkeypatch: pytest.MonkeyPatch, **kwargs: object) -> None:
    monkeypatch.setattr(jobs, "wait_for_upstream", functools.partial(wait_for_upstream, **kwargs))


@pytest.mark.parametrize(
    "end_state",
    [Completed, Failed, Crashed, Cancelled],
    ids=["completed", "failed", "crashed", "cancelled"],
)
def test_a_flow_holds_its_command_until_its_upstream_run_ends(
    end_state: Callable[[], State],
    runner: FakeRunner,
    upstream_run: MakeRun,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sweep = upstream_run(Running())
    commands_started_while_running: list[int] = []

    def upstream_ends_on_the_third_poll() -> None:
        commands_started_while_running.append(len(runner.calls))
        if len(commands_started_while_running) == 3:
            _set_state(sweep, end_state())

    clock = FakeClock(on_sleep=upstream_ends_on_the_third_poll)
    _waiting_with(monkeypatch, sleep=clock.sleep, clock=clock)

    state = jobs.backlotter_daily(return_state=True)

    assert state.is_completed()
    # It slept three polls with the upstream still running and no command started,
    # and ran its command once the upstream ended, whatever state it ended in.
    assert clock.sleeps == [POLL_SECONDS] * 3
    assert commands_started_while_running == [0, 0, 0]
    assert len(runner.calls) == 1


@pytest.mark.parametrize(
    ("minutes_from_now", "polls"),
    [(-10, 1), (-40, 0), (120, 0)],
    ids=["scheduled-10m-ago-is-waited-for", "scheduled-40m-ago-is-not", "scheduled-in-2h-is-not"],
)
def test_a_flow_waits_for_a_late_upstream_run_but_not_a_missed_or_future_one(
    minutes_from_now: int,
    polls: int,
    runner: FakeRunner,
    upstream_run: MakeRun,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scheduled = datetime.now(UTC) + timedelta(minutes=minutes_from_now)
    sweep = upstream_run(Scheduled(scheduled_time=scheduled))
    # A worker picks the late run up and it completes while the flow sleeps.
    clock = FakeClock(on_sleep=lambda: _set_state(sweep, Completed()))
    _waiting_with(monkeypatch, sleep=clock.sleep, clock=clock)

    state = jobs.backlotter_daily(return_state=True)

    assert state.is_completed()
    assert clock.sleeps == [POLL_SECONDS] * polls
    assert len(runner.calls) == 1


@pytest.mark.parametrize(
    ("state", "in_flight"),
    [
        (lambda: Running(), True),
        (lambda: Pending(), True),
        # A late run not yet picked up.
        (lambda: Scheduled(scheduled_time=datetime.now(UTC) - timedelta(minutes=10)), True),
        # Later today: not in flight.
        (lambda: Scheduled(scheduled_time=datetime.now(UTC) + timedelta(hours=2)), False),
        # Past the tolerance: a worker would record it Missed and run nothing.
        (lambda: Scheduled(scheduled_time=datetime.now(UTC) - timedelta(minutes=40)), False),
        (lambda: Completed(), False),
    ],
    ids=["running", "pending", "late-10m", "scheduled-in-2h", "late-40m", "completed"],
)
def test_which_upstream_runs_are_in_flight(
    state: Callable[[], State], in_flight: bool, upstream_run: MakeRun
) -> None:
    upstream_run(state())

    assert flows_in_flight([SWEEP]) == ({SWEEP} if in_flight else set())


def test_at_the_cap_the_command_runs_and_a_warning_names_the_upstream(
    runner: FakeRunner,
    upstream_run: MakeRun,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    upstream_run(Running())
    clock = FakeClock()
    # A shortened cap and poll: the upstream never ends, so the cap ends the wait.
    _waiting_with(
        monkeypatch, sleep=clock.sleep, clock=clock, poll_seconds=2.0, max_wait_seconds=5.0
    )

    with caplog.at_level(logging.WARNING):
        state = jobs.run_job(DAILY)

    # Two full polls, then the last one cut to what is left of the cap.
    assert clock.sleeps == [2.0, 2.0, 1.0]
    assert state.is_completed()
    assert len(runner.calls) == 1
    assert any(
        "still in flight" in record.getMessage() and SWEEP in record.getMessage()
        for record in caplog.records
    )


def test_the_cap_and_poll_are_the_spec_s() -> None:
    assert (MAX_WAIT_SECONDS, POLL_SECONDS) == (45 * 60, 30)
    assert wait.LATE_LOOKBACK == timedelta(minutes=30)


def test_the_wait_logs_how_long_it_waited_and_for_which_flow(
    upstream_run: MakeRun, caplog: pytest.LogCaptureFixture
) -> None:
    sweep = upstream_run(Running())
    clock = FakeClock(on_sleep=lambda: _set_state(sweep, Completed()))

    with caplog.at_level(logging.INFO):
        wait_for_upstream(DAILY, sleep=clock.sleep, clock=clock)

    assert f"backlotter-daily: waited 30 s for {SWEEP}" in caplog.messages


def test_a_row_that_runs_after_nothing_makes_no_api_read(
    runner: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    read = RecordingReader()
    _waiting_with(monkeypatch, read=read)

    state = jobs.backlotter_hourly(return_state=True)

    assert state.is_completed()
    assert read.calls == []
    assert len(runner.calls) == 1


@pytest.mark.parametrize(
    ("outcomes", "polls", "expected_log"),
    [
        ((RuntimeError("the server is down"),), 0, "after waiting 0 s; running now"),
        (
            ({SWEEP}, RuntimeError("the server went down mid-wait")),
            1,
            f"after waiting 30 s for {SWEEP}; running now",
        ),
    ],
    ids=["first-read", "a-later-read"],
)
def test_when_the_api_read_raises_the_command_still_runs_and_it_is_logged(
    outcomes: tuple[set[str] | Exception, ...],
    polls: int,
    expected_log: str,
    runner: FakeRunner,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    read = RecordingReader(*outcomes)
    clock = FakeClock()
    _waiting_with(monkeypatch, read=read, sleep=clock.sleep, clock=clock)

    with caplog.at_level(logging.WARNING):
        state = jobs.run_job(DAILY)

    assert state.is_completed()
    assert read.calls == [(SWEEP,)] * len(outcomes)
    assert clock.sleeps == [POLL_SECONDS] * polls
    assert len(runner.calls) == 1
    failures = [r for r in caplog.records if "could not read the runs of" in r.getMessage()]
    assert len(failures) == 1 and failures[0].exc_info
    assert expected_log in failures[0].getMessage()


def test_a_scheduled_run_31_minutes_late_is_missed_before_any_wait(
    runner: FakeRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    late = FlowRun.model_validate(
        {
            "flow_id": uuid.uuid4(),
            "auto_scheduled": True,
            "expected_start_time": datetime.now(UTC) - timedelta(minutes=31),
        }
    )
    monkeypatch.setattr(jobs, "_current_flow_run", lambda: late)
    read = RecordingReader()
    _waiting_with(monkeypatch, read=read)

    state = jobs.backlotter_daily(return_state=True)

    assert (state.type, state.name) == (StateType.CANCELLED, "Missed")
    assert read.calls == []
    assert runner.calls == []
