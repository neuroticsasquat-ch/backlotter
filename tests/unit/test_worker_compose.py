"""The worker's compose file passes the API's environment (project spec §4.12, NEU-2657).

Every scheduled job runs in the worker, so a variable the API's compose file passes and the
worker's does not is a job running on the code default, silently: a missing `SWEEP_ENABLED`
is a sweep that admits nothing and reports green. The two files are compared by name and by
expression. The worker's are the API's plus `PREFECT_API_URL` and `PREFECT_API_AUTH_STRING`,
less Coolify's `SERVICE_FQDN_*` routing variable (the worker has no domain), and every
shared expression is the API's except `OTEL_RESOURCE_ATTRIBUTES`, which names the worker.

Read with a regex, as `test_config.py` reads the prod file's fallbacks: what is compared is
each variable's expression as written, which a YAML loader would only hand back unchanged.
"""

import re
from functools import cache
from pathlib import Path

import pytest

_ROOT = Path(__file__).parents[2]
_API_COMPOSE = _ROOT / "docker-compose.prod.yml"
_WORKER_COMPOSE = _ROOT / "docker-compose.worker.yml"

_WORKER_ONLY = frozenset({"PREFECT_API_URL", "PREFECT_API_AUTH_STRING"})
_API_ONLY_PREFIX = "SERVICE_FQDN_"
_OTEL = "OTEL_RESOURCE_ATTRIBUTES"

# A service's environment entry, `      NAME: "expression"`: six spaces in, under one service.
_VARIABLE = re.compile(r'^ {6}(?P<name>[A-Z][A-Z0-9_]*): "(?P<expression>.*)"\s*$')


def _environment(text: str) -> dict[str, str]:
    """Each variable a compose file's one service passes, by name, to its expression as written.

    Every line of the `environment:` block must be a comment or a `NAME: "expression"` entry:
    an entry written any other way (unquoted, single-quoted, a list item) would otherwise be
    invisible here, and a variable added that way to one file would pass the parity check."""
    found: dict[str, str] = {}
    in_environment = False
    for line in text.splitlines():
        if line == "    environment:":
            in_environment = True
            continue
        if not in_environment or not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith("      "):
            in_environment = False
            continue
        match = _VARIABLE.match(line)
        assert match is not None, f'not a NAME: "expression" entry: {line.strip()!r}'
        name = match.group("name")
        assert name not in found, f"{name} is passed twice"
        found[name] = match.group("expression")
    return found


def _parity_problems(api: dict[str, str], worker: dict[str, str]) -> list[str]:
    """Every way `worker` fails to be `api`'s environment as the worker's file must pass it."""
    expected = {name for name in api if not name.startswith(_API_ONLY_PREFIX)} | _WORKER_ONLY
    problems = [f"{name} is missing from the worker" for name in sorted(expected - worker.keys())]
    problems += [f"{name} is only in the worker" for name in sorted(worker.keys() - expected)]
    for name in sorted((api.keys() & worker.keys()) - {_OTEL}):
        if api[name] != worker[name]:
            problems.append(f"{name} is {worker[name]!r} in the worker, {api[name]!r} in the API")
    if _OTEL in api and _OTEL in worker:
        renamed = api[_OTEL].replace(
            "service.name=upcoming-movies-backend", "service.name=backlotter-worker"
        )
        if worker[_OTEL] != renamed:
            problems.append(f"{_OTEL} is {worker[_OTEL]!r} in the worker, not {renamed!r}")
    return problems


@cache
def _files() -> tuple[dict[str, str], dict[str, str]]:
    return _environment(_API_COMPOSE.read_text()), _environment(_WORKER_COMPOSE.read_text())


def test_the_worker_passes_the_apis_environment() -> None:
    api, worker = _files()

    assert len(api) > 50, "the API's environment was not read"
    assert _parity_problems(api, worker) == []


def test_the_worker_names_itself_in_its_traces() -> None:
    _, worker = _files()

    assert "service.name=backlotter-worker," in worker[_OTEL]


def test_a_variable_added_to_the_api_only_fails() -> None:
    api, worker = _files()

    problems = _parity_problems({**api, "NEW_KNOB": "${NEW_KNOB:-1}"}, worker)

    assert problems == ["NEW_KNOB is missing from the worker"]


def test_a_variable_added_to_the_worker_only_fails() -> None:
    api, worker = _files()

    problems = _parity_problems(api, {**worker, "NEW_KNOB": "${NEW_KNOB:-1}"})

    assert problems == ["NEW_KNOB is only in the worker"]


def test_a_different_expression_fails() -> None:
    api, worker = _files()

    problems = _parity_problems(api, {**worker, "LINK_BATCH_SIZE": "${LINK_BATCH_SIZE:-20}"})

    assert problems == [
        "LINK_BATCH_SIZE is '${LINK_BATCH_SIZE:-20}' in the worker, "
        "'${LINK_BATCH_SIZE:-10}' in the API"
    ]


def test_the_apis_service_name_in_the_worker_fails() -> None:
    api, worker = _files()

    problems = _parity_problems(api, {**worker, _OTEL: api[_OTEL]})

    assert len(problems) == 1
    assert problems[0].startswith(f"{_OTEL} is ")


def test_an_entry_the_parser_cannot_read_fails() -> None:
    text = (
        "services:\n"
        "  api:\n"
        "    environment:\n"
        '      DATABASE_URL: "${DATABASE_URL}"\n'
        "      NEW_KNOB: ${NEW_KNOB:-1}\n"
        "    healthcheck:\n"
    )

    with pytest.raises(AssertionError, match="NEW_KNOB"):
        _environment(text)
