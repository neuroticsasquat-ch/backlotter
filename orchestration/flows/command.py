"""Run a job's command and map its exit to the flow run's state (project spec §4.7).

Ported from tvbf's `orchestration/flows/command.py` (its NEU-2552), with backlotter's
command and exit codes. A job reports through its exit code and its own deadman ping
(`upmovies.pipeline_run._ping`). Prefect records the first and leaves the second alone,
except where the job cannot ping: killed by the flow's timeout, dead by a signal, or
stopped with the flow's own process. Then the flow pings the job's deadman down itself.

The flow never imports `upmovies`: it meets the job at an argument list and an exit
code (spec §4.1). The command's stdout and stderr are inherited, so they reach the
container's log and SigNoz, never Prefect's database: the digest jobs log per reader.
"""

import contextlib
import logging
import os
import signal
import subprocess
import time
from collections.abc import Mapping, Sequence

import httpx
from prefect.client.schemas.objects import State
from prefect.exceptions import MissingContextError
from prefect.logging import get_run_logger
from prefect.states import Completed, Failed

# The command Coolify's tasks run today, wrapper included (spec §4.7). The wrapper is
# what gives a run its `pipeline_run <argv>` root span in SigNoz (ADR-0025), so it is
# not optional.
WRAPPER = "/usr/local/bin/opentelemetry-instrument"
# The app's interpreter: the image's system Python, never /opt/prefect-venv's.
PYTHON = "/usr/local/bin/python"
MODULE = "upmovies.pipeline_run"
WORKING_DIRECTORY = "/app"
# How long a command has to stop after SIGTERM before it is sent SIGKILL.
TERM_GRACE_SECONDS = 30.0
# The same, when the flow's own process is being stopped. Shorter, because the worker
# SIGKILLs the flow itself 30 s after its SIGTERM, and the command must be killed
# before then or it is orphaned.
STOP_GRACE_SECONDS = 10.0
# The deadman protocol of `pipeline_run._ping` (spec §3.2).
MAX_PING_MESSAGE = 250
PING_TIMEOUT_SECONDS = 5.0

# `pipeline_run.main` returns 0, 1 or 2. 1 is a failed stage, a crash or the schema
# check, and the job pinged down. 2 is a usage error, which pings nothing: it means the
# deployments table is wrong, and a test in the app's suite prevents it (spec §4.7).
EXIT_OK = 0
EXIT_USAGE = 2


def argv_for(*args: str) -> list[str]:
    """The command that runs `pipeline_run` with `args`, behind the wrapper (spec §4.7).

    The one place a command's argument list is built. Nothing is ever joined into a
    shell string.
    """
    return [WRAPPER, PYTHON, "-m", MODULE, *args]


def ping_down(url: str, message: str) -> None:
    """Ping a deadman down. An empty URL is a no-op; a failed ping is swallowed.

    The parameters replace any query string on the URL, as the job's own ping does.
    """
    if not url:
        return
    params = {"status": "down", "msg": message[:MAX_PING_MESSAGE]}
    # The missed ping is itself what the monitor alerts on, so nothing here may raise
    # into the flow, or change the run's state. The URL carries the push token, so
    # neither it nor a traceback that might quote it is logged: the type alone.
    try:
        httpx.get(httpx.URL(url).copy_with(params=params), timeout=PING_TIMEOUT_SECONDS)
    except Exception as e:
        run_logger().warning("the deadman ping failed: %s", type(e).__name__)


def run_logger() -> logging.Logger | logging.LoggerAdapter[logging.Logger]:
    """The flow run's logger, or a plain one outside a run (a direct call in a test)."""
    try:
        return get_run_logger()
    except MissingContextError:
        return logging.getLogger(__name__)


def _stop_group(proc: subprocess.Popen[bytes], grace_seconds: float) -> None:
    """SIGTERM the command's process group, then SIGKILL it after the grace.

    The SIGKILL goes to the group whether or not the command itself has exited, so a
    child that ignored SIGTERM goes too; and it goes even if the wait is cut short by
    the flow being stopped. The group's id is not reused while any member lives.
    """
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGTERM)
    try:
        proc.wait(timeout=grace_seconds)
    except subprocess.TimeoutExpired:
        pass
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
    proc.wait()


def run_command(
    argv: Sequence[str],
    *,
    job: str,
    timeout_seconds: float,
    deadman_env: str,
    grace_seconds: float = TERM_GRACE_SECONDS,
    stop_grace_seconds: float = STOP_GRACE_SECONDS,
    environ: Mapping[str, str] = os.environ,
) -> State:
    """Run `argv` to its end and return the state its exit maps to.

    `argv` must begin as `argv_for` builds it: the wrapper, the app's interpreter, `-m`
    and `upmovies.pipeline_run`, followed by a mode, since `pipeline_run` given none
    runs `daily`. The command runs in `/app`, with the worker's environment, in a
    session of its own, so the flow can stop it and everything it started as one
    process group. `deadman_env` names the variable holding the job's deadman URL.
    """
    expected = argv_for()
    if list(argv[: len(expected)]) != expected:
        raise ValueError(f"a flow runs only {' '.join(expected)}, not {list(argv)}")
    if len(argv) == len(expected):
        raise ValueError(f"a flow names the mode {MODULE} runs, not {list(argv)}")
    logger = run_logger()
    url = environ.get(deadman_env, "")
    logger.info("Running %s", list(argv))
    started = time.monotonic()
    proc = subprocess.Popen(
        list(argv),
        cwd=WORKING_DIRECTORY,
        env=dict(environ),
        start_new_session=True,
    )
    try:
        code = proc.wait(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        # The ping goes before the stop, as on the stop path below: if the flow's own
        # process is told to stop during the grace, the ping has already gone.
        message = f"{job}: killed by the flow's timeout after {timeout_seconds:g} s"
        ping_down(url, message)
        _stop_group(proc, grace_seconds)
        logger.error(message)
        return Failed(name="Timed out", message=message)
    except BaseException:
        # The flow's own process was told to stop (Prefect raises its SIGTERM as an
        # exception). The worker stops only the flow's process group, not the
        # command's session, so the command is stopped here before the flow exits.
        # The ping goes first: the stop may not finish before the worker's SIGKILL.
        # The job's run row goes stale and stale-run cleanup cancels it (spec §3.2).
        message = f"{job}: stopped with the flow's process"
        ping_down(url, message)
        logger.warning("%s after %s s", message, round(time.monotonic() - started))
        _stop_group(proc, stop_grace_seconds)
        raise
    logger.info("%s exited %s after %s s", job, code, round(time.monotonic() - started))
    if code < 0:
        message = f"{job}: died by signal {-code}"
        logger.error(message)
        ping_down(url, message)
        return Failed(name="Killed", message=message)
    if code == EXIT_OK:
        return Completed()
    if code == EXIT_USAGE:
        return Failed(message=f"{job}: exited {code}, a usage error in its arguments")
    return Failed(message=f"{job}: exited {code}")
