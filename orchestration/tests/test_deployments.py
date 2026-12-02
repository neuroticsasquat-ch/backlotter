"""The deployments table (project spec §4.9).

Its rows are checked against the app, a mode `pipeline_run` exports, a cadence and a
`Settings` alias, in the app's suite (`tests/unit/test_orchestration_deployments.py`),
because this environment cannot import `upmovies`.
"""

import ast
import sys
from pathlib import Path

from flows import deployments
from flows.deployments import BY_FLOW, DEPLOYMENTS


def test_every_flow_name_starts_with_backlotter() -> None:
    # The server is shared by every app on the box: the prefix is backlotter's namespace.
    assert all(row.flow.startswith("backlotter-") for row in DEPLOYMENTS)


def test_flow_names_are_unique() -> None:
    assert len(BY_FLOW) == len(DEPLOYMENTS) == 8


def test_every_row_has_a_timeout() -> None:
    assert all(row.timeout_seconds > 0 for row in DEPLOYMENTS)


def test_only_the_cut_over_rows_are_active() -> None:
    # Each row is set active by its cutover ticket (spec §4.16); until then Coolify still
    # runs the job and Prefect starts none of it. Stage 1 moved the purge (NEU-2658), stage 2
    # the hourly job and providers (NEU-2659), stage 3 the sweep and the daily job (NEU-2660).
    assert [row.flow for row in DEPLOYMENTS if row.active] == [
        "backlotter-hourly",
        "backlotter-providers",
        "backlotter-sweep",
        "backlotter-purge",
        "backlotter-daily",
    ]


def test_every_active_row_waits_only_for_active_rows() -> None:
    # A flow's wait sees only runs Prefect started (spec §4.10), so a row Prefect starts
    # that waits for a job still on Coolify would wait for nothing. That is why the sweep and
    # the daily job move in one stage (spec §4.16).
    for row in DEPLOYMENTS:
        if row.active:
            assert all(BY_FLOW[upstream].active for upstream in row.runs_after), row.flow


def test_every_runs_after_name_is_a_flow_in_the_table() -> None:
    for row in DEPLOYMENTS:
        assert set(row.runs_after) <= set(BY_FLOW), row.flow


def test_the_runs_after_graph_has_no_cycle() -> None:
    done: set[str] = set()

    def visit(flow: str, path: tuple[str, ...]) -> None:
        assert flow not in path, f"cycle: {' -> '.join((*path, flow))}"
        if flow in done:
            return
        for upstream in BY_FLOW[flow].runs_after:
            visit(upstream, (*path, flow))
        done.add(flow)

    for row in DEPLOYMENTS:
        visit(row.flow, ())


def test_every_row_is_on_the_one_pool_with_a_tolerance() -> None:
    assert {row.pool for row in DEPLOYMENTS} == {"backlotter-jobs"}
    assert {row.tolerance_minutes for row in DEPLOYMENTS} == {30}


def test_the_table_imports_only_the_standard_library() -> None:
    tree = ast.parse(Path(deployments.__file__).read_text())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "a relative import is not the standard library"
            imported.add((node.module or "").split(".")[0])

    assert imported, "no imports found: the check read the wrong file"
    assert imported <= sys.stdlib_module_names, imported - sys.stdlib_module_names
