"""The version guard a worker runs before it starts (project spec §4.12)."""

import prefect
import pytest
from prefect.settings import PREFECT_API_URL, temporary_settings

from flows import guard

# Nothing listens on the discard port, so a request there is refused at once.
NO_SERVER = "http://127.0.0.1:9/api"


@pytest.mark.parametrize(
    ("server", "installed"),
    [("3.9.5", "3.9.5"), ("3.9.6", "3.9.5"), ("3.10.0", "3.9.5"), ("4.0.0", "3.9.5")],
)
def test_check_passes_a_server_as_new_or_newer(server: str, installed: str) -> None:
    guard.check(server, installed)


@pytest.mark.parametrize(
    ("server", "installed"),
    [("3.9.4", "3.9.5"), ("3.9.5", "3.10.0"), ("3.9.5", "3.9.6rc1")],
)
def test_check_refuses_an_older_server_naming_both(server: str, installed: str) -> None:
    with pytest.raises(guard.GuardError) as raised:
        guard.check(server, installed)
    assert server in str(raised.value)
    assert installed in str(raised.value)


def test_check_refuses_a_version_it_cannot_read() -> None:
    with pytest.raises(guard.GuardError, match="cannot compare"):
        guard.check("not-a-version", "3.9.5")


def test_main_passes_against_a_server_of_the_same_version(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert guard.main() == 0
    assert f"server Prefect {prefect.__version__}" in capsys.readouterr().out


def test_main_passes_against_a_newer_server() -> None:
    assert guard.main(installed="3.0.0") == 0


def test_main_refuses_an_older_server_naming_both(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert guard.main(installed="99.0.0") == 1
    err = capsys.readouterr().err
    assert prefect.__version__ in err
    assert "99.0.0" in err


def test_main_refuses_when_the_server_does_not_answer(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with temporary_settings(updates={PREFECT_API_URL: NO_SERVER}):
        assert guard.main() == 1
    assert "did not answer" in capsys.readouterr().err


def test_main_refuses_when_the_server_refuses_the_request(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # A path the server does not serve answers 404, as a wrong auth string gets 401.
    with temporary_settings(updates={PREFECT_API_URL: f"{PREFECT_API_URL.value()}/x"}):
        assert guard.main() == 1
    assert "refused the request (404)" in capsys.readouterr().err


def test_main_refuses_without_an_api_url(capsys: pytest.CaptureFixture[str]) -> None:
    # Otherwise Prefect starts a server of its own version and the check passes.
    with temporary_settings(restore_defaults={PREFECT_API_URL}):
        assert guard.main() == 1
    assert "PREFECT_API_URL is not set" in capsys.readouterr().err
