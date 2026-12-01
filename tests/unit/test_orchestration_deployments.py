"""Every row of the Prefect deployments table names a job this app can run (spec §4.7, §4.9).

A typo in a row's mode would otherwise be a usage error at its first scheduled run, and a
typo in its deadman variable a monitor nobody pings. The table is loaded by its path: the
app's environment has no Prefect, and the table imports only the standard library so
that it can be.
"""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from upmovies.app.services.digest_sender import SEND_CADENCES
from upmovies.config import WEEKDAYS, Settings
from upmovies.pipeline_run import MODES

TABLE = Path(__file__).parents[2] / "orchestration" / "flows" / "deployments.py"


def _load_table() -> ModuleType:
    spec = importlib.util.spec_from_file_location("orchestration_deployments", TABLE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # A dataclass resolves its module through sys.modules while it is being built.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


table = _load_table()
ROWS = table.DEPLOYMENTS


def test_the_table_has_a_row_for_every_job() -> None:
    assert len(ROWS) == 8


@pytest.mark.parametrize("row", ROWS, ids=lambda row: row.flow)
def test_a_rows_mode_is_one_pipeline_run_exports(row: Any) -> None:
    assert row.mode in MODES


@pytest.mark.parametrize("row", ROWS, ids=lambda row: row.flow)
def test_a_digest_row_carries_a_cadence_and_no_other_row_an_argument(row: Any) -> None:
    if row.mode == "digest":
        assert len(row.args) == 2
        assert row.args[1] in SEND_CADENCES
    else:
        assert row.args == (row.mode,)


@pytest.mark.parametrize("row", ROWS, ids=lambda row: row.flow)
def test_a_rows_deadman_is_a_settings_alias(row: Any) -> None:
    aliases = {field.alias for field in Settings.model_fields.values()}

    assert row.deadman_env in aliases


def test_the_weekly_digest_runs_on_the_default_slate_weekday() -> None:
    # AGENTS.md's gotcha: the daily digest carries the slate on `SLATE_WEEKDAY`, and the
    # weekly always does. Nothing else holds the weekly's schedule to that day.
    [weekly] = [row for row in ROWS if row.args == ("digest", "weekly")]
    default = Settings.model_fields["slate_weekday"].default
    # Cron counts Sunday as 0; `date.weekday()`, which `WEEKDAYS` follows, Monday.
    cron_weekday = (WEEKDAYS.index(default) + 1) % 7

    assert weekly.cron.split()[4] == str(cron_weekday)
