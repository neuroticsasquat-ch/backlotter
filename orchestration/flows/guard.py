"""Refuse to start a worker in front of an older server (project spec §4.12).

    /opt/prefect-venv/bin/python -m flows.guard

Ported from tvbf's `orchestration/flows/guard.py` (its NEU-2555), itself ss.fm's
(NEU-2532). Prefect supports a client only when it is the same version as its server or
older; a newer one typically gets 422s. The server is ops' and upgraded by hand, server
first, then this project's pin, so a merged pin bump that ran ahead of the server would
put a newer client in front of it. `scripts/backlotter-worker.sh` runs this before it
registers or starts anything: it exits non-zero, naming both versions, and a container
that exits never becomes healthy, so Coolify keeps the old one.

It also exits non-zero when the server does not answer, and when `PREFECT_API_URL` is
unset: Prefect's client would then start a temporary server of its own version, and
the check would pass against itself.
"""

import sys

import httpx
import prefect
from packaging.version import InvalidVersion, Version
from prefect import get_client
from prefect.settings import PREFECT_API_URL


class GuardError(RuntimeError):
    """The worker must not start. The message says why."""


def check(server: str, installed: str) -> None:
    """Raise unless a client at `installed` may talk to a server at `server`."""
    try:
        older = Version(server) < Version(installed)
    except InvalidVersion as exc:
        raise GuardError(
            f"cannot compare server version {server!r} with installed Prefect {installed!r}: {exc}"
        ) from exc
    if older:
        raise GuardError(
            f"the server runs Prefect {server}, older than the installed "
            f"Prefect {installed}: upgrade the server first"
        )


def server_version() -> str:
    """The Prefect version the server at `PREFECT_API_URL` reports."""
    url = PREFECT_API_URL.value()
    if not url:
        raise GuardError("PREFECT_API_URL is not set")
    try:
        with get_client(sync_client=True) as client:
            version = client.api_version()
    except httpx.HTTPStatusError as exc:
        # A wrong PREFECT_API_AUTH_STRING lands here, as a 401.
        status = exc.response.status_code
        raise GuardError(f"the server at {url} refused the request ({status})") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise GuardError(f"the server at {url} did not answer: {exc}") from exc
    if not isinstance(version, str):
        raise GuardError(f"the server at {url} reported no version: {version!r}")
    return version


def main(*, installed: str | None = None) -> int:
    """0 when a worker may start; 1, saying why on stderr, when it must not."""
    installed = prefect.__version__ if installed is None else installed
    try:
        server = server_version()
        check(server, installed)
    except GuardError as exc:
        print(f"flows.guard: {exc}", file=sys.stderr)
        return 1
    print(f"flows.guard: server Prefect {server}, installed Prefect {installed}: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
