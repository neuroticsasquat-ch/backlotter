"""run_command: a job's exit becomes the flow run's state (project spec §4.7).

The stand-in command is `env`, standing in for the wrapper, running this test run's
interpreter with `-m upmovies.pipeline_run`: a stub module written into the command's
working directory, which runs the code it is given as its argument. `env` execs its
argument, as `opentelemetry-instrument` does, so the command's pid, exit code and
signals are the interpreter's. CI runs these tests with no `/app` and no app
interpreter, so the module's wrapper, interpreter and working directory are pointed at
this test run's own for every test here.
"""

import os
import shutil
import signal
import sys
import threading
import time
import uuid
from pathlib import Path

import httpx
import pytest
from prefect import flow
from prefect.client.orchestration import get_client
from prefect.client.schemas.filters import LogFilter, LogFilterFlowRunId
from prefect.client.schemas.objects import State, StateType
from prefect.logging.handlers import APILogWorker

from flows import command
from flows.command import argv_for, ping_down, run_command

DEADMAN = "TEST_DEADMAN_PING_URL"
URL = "https://kuma.example/api/push/token"
ENVIRON = {**os.environ, DEADMAN: URL}
# Read before the autouse fixture patches them: these are what ships.
SHIPPED = argv_for("purge")

# The stand-in for `upmovies.pipeline_run`: it runs its first argument as code.
STUB = "import sys\nexec(sys.argv[1])\n"


@pytest.fixture(autouse=True)
def stand_in_command(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    env = shutil.which("env")
    assert env is not None
    package = tmp_path / "upmovies"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "pipeline_run.py").write_text(STUB)
    monkeypatch.setattr(command, "WRAPPER", env)
    monkeypatch.setattr(command, "PYTHON", sys.executable)
    monkeypatch.setattr(command, "WORKING_DIRECTORY", str(tmp_path))


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[httpx.URL]:
    """Every request the deadman ping makes, in place of sending it."""
    requests: list[httpx.URL] = []
    monkeypatch.setattr(command.httpx, "get", lambda url, timeout: requests.append(url))
    return requests


def _downs(sent: list[httpx.URL]) -> list[str]:
    """The message of each request, after checking it is a `status=down` to the deadman."""
    for url in sent:
        assert url.copy_with(params=None) == httpx.URL(URL)
        assert url.params["status"] == "down"
    return [url.params["msg"] for url in sent]


def _run(
    code: str,
    *,
    job: str = "purge",
    timeout_seconds: float = 30,
    grace_seconds: float = command.TERM_GRACE_SECONDS,
    stop_grace_seconds: float = command.STOP_GRACE_SECONDS,
    environ: dict[str, str] = ENVIRON,
) -> State:
    return run_command(
        argv_for(code),
        job=job,
        timeout_seconds=timeout_seconds,
        deadman_env=DEADMAN,
        grace_seconds=grace_seconds,
        stop_grace_seconds=stop_grace_seconds,
        environ=environ,
    )


@flow
def exits_with(code: int) -> State:
    """A flow whose command exits with `code`, so the state is the run's own."""
    return _run(f"raise SystemExit({code})")


@pytest.mark.parametrize(
    ("code", "state_type"),
    [(0, StateType.COMPLETED), (1, StateType.FAILED), (2, StateType.FAILED)],
)
def test_an_exit_code_becomes_the_runs_state(
    code: int, state_type: StateType, sent: list[httpx.URL]
) -> None:
    state = exits_with(code, return_state=True)

    assert state.type == state_type
    # A command that exits by itself pinged for itself (0, 1), or must not be pinged
    # for (2, a usage error): the flow sends nothing.
    assert sent == []


def test_a_command_past_its_timeout_is_terminated_then_killed(
    tmp_path: Path, sent: list[httpx.URL]
) -> None:
    termed = tmp_path / "termed"
    pid_file = tmp_path / "pid"
    # Ignores SIGTERM after noting it, so only SIGKILL ends it.
    code = (
        "import os, signal, time, pathlib\n"
        f"p = pathlib.Path({str(termed)!r})\n"
        "signal.signal(signal.SIGTERM, lambda *a: p.write_text('yes'))\n"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()))\n"
        "while True: time.sleep(0.05)\n"
    )

    state = _run(code, job="sweep", timeout_seconds=1, grace_seconds=0.5)

    assert pid_file.exists(), "the command never started"
    assert termed.read_text() == "yes"
    assert (state.type, state.name) == (StateType.FAILED, "Timed out")
    # The command led its own session, so its process group's id is its pid.
    with pytest.raises(ProcessLookupError):
        os.killpg(int(pid_file.read_text()), 0)
    assert _downs(sent) == ["sweep: killed by the flow's timeout after 1 s"]


def _alive(pid: int) -> bool:
    """Whether `pid` is a live process: a reparented zombie is not."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except (FileNotFoundError, ProcessLookupError):
        # A process reaped mid-read raises ESRCH, not ENOENT.
        return False
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


def _gone(pid: int) -> bool:
    deadline = time.monotonic() + 5
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    return not _alive(pid)


def test_a_child_that_ignores_sigterm_is_killed_with_its_group(
    tmp_path: Path, sent: list[httpx.URL]
) -> None:
    child_pid = tmp_path / "child"
    # The command exits on SIGTERM at once; the child it started ignores SIGTERM.
    child = "import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(60)\n"
    code = (
        "import subprocess, sys, time, pathlib\n"
        f"c = subprocess.Popen([sys.executable, '-c', {child!r}])\n"
        f"pathlib.Path({str(child_pid)!r}).write_text(str(c.pid))\n"
        "time.sleep(60)\n"
    )

    state = _run(code, timeout_seconds=1, grace_seconds=0.5)

    assert state.name == "Timed out"
    assert _gone(int(child_pid.read_text()))


_DIE_BY_SIGKILL = "import os, signal; os.kill(os.getpid(), signal.SIGKILL)"


def test_a_command_that_dies_by_a_signal_pings_down(sent: list[httpx.URL]) -> None:
    state = _run(_DIE_BY_SIGKILL)

    assert (state.type, state.name) == (StateType.FAILED, "Killed")
    assert _downs(sent) == ["purge: died by signal 9"]


class _Stop(Exception):
    """Stands in for Prefect's TerminationSignal, raised on the flow's SIGTERM."""


def test_a_stopped_flow_pings_down_and_stops_its_command(
    tmp_path: Path, sent: list[httpx.URL]
) -> None:
    pid_file = tmp_path / "pid"
    child_pid = tmp_path / "child"
    # The command and a child of its own, both in the command's process group.
    code = (
        "import os, subprocess, sys, time, pathlib\n"
        "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"pathlib.Path({str(child_pid)!r}).write_text(str(c.pid))\n"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()))\n"
        "time.sleep(60)\n"
    )

    def raise_stop(*_: object) -> None:
        raise _Stop

    previous = signal.signal(signal.SIGTERM, raise_stop)
    timer = threading.Timer(1.0, os.kill, (os.getpid(), signal.SIGTERM))
    timer.start()
    try:
        with pytest.raises(_Stop):
            _run(code, stop_grace_seconds=1)
    finally:
        timer.cancel()
        signal.signal(signal.SIGTERM, previous)

    assert _gone(int(pid_file.read_text()))
    assert _gone(int(child_pid.read_text()))
    assert _downs(sent) == ["purge: stopped with the flow's process"]


def test_a_flow_stopped_during_the_timeouts_grace_has_already_pinged(
    tmp_path: Path, sent: list[httpx.URL]
) -> None:
    pid_file = tmp_path / "pid"
    # Ignores SIGTERM, so the flow is stopped while it waits out the grace.
    code = (
        "import os, signal, time, pathlib\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()))\n"
        "time.sleep(60)\n"
    )

    def raise_stop(*_: object) -> None:
        raise _Stop

    previous = signal.signal(signal.SIGTERM, raise_stop)
    timer = threading.Timer(1.0, os.kill, (os.getpid(), signal.SIGTERM))
    timer.start()
    try:
        with pytest.raises(_Stop):
            _run(code, job="sweep", timeout_seconds=0.5, grace_seconds=30)
    finally:
        timer.cancel()
        signal.signal(signal.SIGTERM, previous)

    assert _gone(int(pid_file.read_text()))
    assert _downs(sent) == ["sweep: killed by the flow's timeout after 0.5 s"]


@pytest.mark.parametrize(
    "argv",
    [
        ["/bin/sh", "-c", "true"],
        ["/usr/local/bin/python", "-m", "upmovies.pipeline_run", "purge"],
        ["/usr/local/bin/opentelemetry-instrument", "/bin/sh", "-c", "true"],
        [
            "/usr/local/bin/opentelemetry-instrument",
            "/usr/local/bin/python",
            "-m",
            "upmovies.deploy_gate",
        ],
        ["/usr/local/bin/opentelemetry-instrument", "/usr/local/bin/python", "-m"],
        [],
    ],
)
def test_only_the_wrapped_pipeline_run_is_run(
    argv: list[str], tmp_path: Path, sent: list[httpx.URL], monkeypatch: pytest.MonkeyPatch
) -> None:
    started = tmp_path / "started"
    # The check reads what ships, not the stand-in.
    monkeypatch.setattr(command, "WRAPPER", SHIPPED[0])
    monkeypatch.setattr(command, "PYTHON", SHIPPED[1])

    with pytest.raises(ValueError, match="runs only"):
        run_command(
            [*argv, f"open({str(started)!r}, 'w')"],
            job="purge",
            timeout_seconds=1,
            deadman_env=DEADMAN,
            environ=ENVIRON,
        )

    assert not started.exists()
    assert sent == []


def test_an_argv_without_a_mode_is_refused(sent: list[httpx.URL]) -> None:
    # `pipeline_run` given no mode runs `daily`, so a flow must name one.
    with pytest.raises(ValueError, match="names the mode"):
        run_command(argv_for(), job="purge", timeout_seconds=1, deadman_env=DEADMAN)

    assert sent == []


def test_the_real_command_is_the_one_coolify_runs_today() -> None:
    assert SHIPPED == [
        "/usr/local/bin/opentelemetry-instrument",
        "/usr/local/bin/python",
        "-m",
        "upmovies.pipeline_run",
        "purge",
    ]


def test_argv_for_puts_the_arguments_after_the_module() -> None:
    assert argv_for("digest", "weekly")[-3:] == [command.MODULE, "digest", "weekly"]


def test_an_unset_deadman_sends_nothing_and_raises_nothing(sent: list[httpx.URL]) -> None:
    environ = {k: v for k, v in os.environ.items() if k != DEADMAN}

    state = _run(_DIE_BY_SIGKILL, environ=environ)

    assert state.name == "Killed"
    assert sent == []


def test_a_ping_that_fails_does_not_change_the_state(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(url: httpx.URL, timeout: float) -> None:
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(command.httpx, "get", refuse)

    assert _run(_DIE_BY_SIGKILL).name == "Killed"


@flow
def prints(reversed_marker: str) -> State:
    # The command prints the marker the right way round, so the line it prints is in
    # no argument list the flow logs.
    return _run(f"print({reversed_marker!r}[::-1], flush=True)")


def test_a_commands_output_stays_out_of_prefects_logs() -> None:
    marker = f"reader-{uuid.uuid4()}@example.com"

    state = prints(marker[::-1], return_state=True)
    APILogWorker.instance().drain()

    assert state.is_completed()
    flow_run_id = state.state_details.flow_run_id
    assert flow_run_id is not None
    with get_client(sync_client=True) as client:
        logs = client.read_logs(
            log_filter=LogFilter(flow_run_id=LogFilterFlowRunId(any_=[flow_run_id]))
        )
    messages = [log.message for log in logs]
    # The flow's own lines are there, so the logs were read.
    assert any("exited 0" in message for message in messages), messages
    assert not any(marker in message for message in messages)


def test_a_ping_down_carries_its_message_cut_to_250_characters(sent: list[httpx.URL]) -> None:
    ping_down(f"{URL}?status=up&msg=stale", "x" * 300)
    ping_down("", "an unset deadman pings nothing")

    assert len(sent) == 1
    # The parameters replace the URL's own query string, as the job's ping does.
    assert dict(sent[0].params) == {"status": "down", "msg": "x" * 250}


def test_a_ping_that_cannot_reach_kuma_does_not_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(url: httpx.URL, timeout: float) -> None:
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(command.httpx, "get", refuse)

    ping_down(URL, "down")
    ping_down("not a url at all ://", "down")
