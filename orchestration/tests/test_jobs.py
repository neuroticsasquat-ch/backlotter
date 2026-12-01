"""The jobs' flows (project spec §4.7, §4.8)."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from prefect import Flow
from prefect.client.schemas.objects import FlowRun, State, StateType

from flows import command, jobs
from flows.deployments import BY_FLOW, DEPLOYMENTS, Deployment


class FakeRunner:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict[str, object]]] = []

    def __call__(self, argv: list[str], **kwargs: object) -> State:
        self.calls.append((argv, kwargs))
        return State(type=StateType.COMPLETED)


@pytest.fixture(autouse=True)
def no_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """The wait is `test_wait.py`'s. Here it would read the server, and could sleep for
    real if an earlier test left an upstream run in flight."""
    monkeypatch.setattr(jobs, "wait_for_upstream", lambda row: None)


@pytest.fixture
def runner(monkeypatch: pytest.MonkeyPatch) -> FakeRunner:
    fake = FakeRunner()
    monkeypatch.setattr(jobs, "run_command", fake)
    return fake


def _flows() -> dict[str, Flow[[], State]]:
    return {v.name: v for v in vars(jobs).values() if isinstance(v, Flow)}


def _scheduled_run(late_by: timedelta) -> FlowRun:
    return FlowRun.model_validate(
        {
            "flow_id": uuid.uuid4(),
            "auto_scheduled": True,
            "expected_start_time": datetime.now(UTC) - late_by,
        }
    )


def test_every_table_row_has_a_flow_and_no_flow_retries() -> None:
    flows = _flows()

    assert sorted(flows) == sorted(BY_FLOW)
    assert all(f.retries == 0 for f in flows.values())
    for row in DEPLOYMENTS:
        assert row.entrypoint == f"flows/jobs.py:{flows[row.flow].fn.__name__}"


@pytest.mark.parametrize("row", DEPLOYMENTS, ids=lambda row: row.flow)
def test_a_flow_runs_its_rows_command(row: Deployment, runner: FakeRunner) -> None:
    state = _flows()[row.flow](return_state=True)

    assert state.is_completed()
    assert runner.calls == [
        (
            [command.WRAPPER, command.PYTHON, "-m", "upmovies.pipeline_run", *row.args],
            {
                "job": row.job,
                "timeout_seconds": row.timeout_seconds,
                "deadman_env": row.deadman_env,
            },
        )
    ]


def test_the_digest_rows_carry_their_cadence_into_the_command_and_the_job_name() -> None:
    weekly = BY_FLOW["backlotter-digest-weekly"]

    assert jobs.argv_for(weekly)[-3:] == ["upmovies.pipeline_run", "digest", "weekly"]
    assert weekly.job == "digest-weekly"


def test_a_late_scheduled_run_is_missed_and_runs_nothing(runner: FakeRunner) -> None:
    row = BY_FLOW["backlotter-sweep"]

    state = jobs.run_job(row, flow_run=_scheduled_run(timedelta(hours=2)), runner=runner)

    assert (state.type, state.name) == (StateType.CANCELLED, "Missed")
    assert runner.calls == []


def test_a_scheduled_run_inside_its_tolerance_runs_its_command(runner: FakeRunner) -> None:
    row = BY_FLOW["backlotter-sweep"]

    state = jobs.run_job(row, flow_run=_scheduled_run(timedelta(minutes=29)), runner=runner)

    assert state.is_completed()
    assert len(runner.calls) == 1
