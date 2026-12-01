"""The pre-deployment command refuses a deploy while a run is in flight (NEU-2649).

The gate opens its own session through `SessionLocal`, so each row is committed before it runs.
"""

import logging
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from upmovies import deploy_gate
from upmovies.config import get_settings
from upmovies.ingest.models import IngestRun

_STALE = timedelta(minutes=get_settings().ingest_stale_run_minutes)


async def _add(session, **row) -> IngestRun:
    run = IngestRun(**row)
    session.add(run)
    await session.commit()
    return run


async def test_a_run_that_heartbeated_a_minute_ago_refuses_the_deploy(session, caplog):
    run = await _add(
        session,
        kind="sweep",
        status="running",
        started_at=datetime.now(UTC) - timedelta(hours=2),
        last_progress_at=datetime.now(UTC) - timedelta(minutes=1),
    )

    with caplog.at_level(logging.INFO, logger=deploy_gate.__name__):
        assert await deploy_gate.check(get_settings()) == 1

    assert f"deploy refused: a sweep run is in flight ({run.id})" in caplog.text
    assert "may proceed" not in caplog.text


async def test_a_run_whose_heartbeat_went_quiet_does_not_refuse_it(session, caplog):
    """Its process is gone already: there is nothing left for a deploy to end."""
    await _add(
        session,
        kind="sweep",
        status="running",
        started_at=datetime.now(UTC) - timedelta(hours=2),
        last_progress_at=datetime.now(UTC) - _STALE - timedelta(minutes=1),
    )

    with caplog.at_level(logging.INFO, logger=deploy_gate.__name__):
        assert await deploy_gate.check(get_settings()) == 0

    assert "no run in flight; the deploy may proceed" in caplog.text


async def test_a_run_that_started_a_minute_ago_and_never_heartbeated_refuses_it(session):
    await _add(
        session,
        kind="feeds",
        status="running",
        started_at=datetime.now(UTC) - timedelta(minutes=1),
    )

    assert await deploy_gate.check(get_settings()) == 1


async def test_with_no_run_at_all_the_deploy_proceeds(session, caplog):
    with caplog.at_level(logging.INFO, logger=deploy_gate.__name__):
        assert await deploy_gate.check(get_settings()) == 0

    assert "no run in flight; the deploy may proceed" in caplog.text


async def test_finished_runs_do_not_refuse_it(session):
    for status in ("succeeded", "failed", "cancelled"):
        await _add(
            session,
            kind="feeds",
            status=status,
            started_at=datetime.now(UTC) - timedelta(minutes=2),
            last_progress_at=datetime.now(UTC) - timedelta(minutes=1),
            finished_at=datetime.now(UTC) - timedelta(minutes=1),
        )

    assert await deploy_gate.check(get_settings()) == 0


async def test_a_database_that_does_not_answer_escapes_so_the_gate_fails_closed(monkeypatch):
    """No `except` anywhere on the path: the error reaches `python -m`, which exits 1."""
    nowhere = create_async_engine("postgresql+asyncpg://nobody@127.0.0.1:1/none")
    monkeypatch.setattr(deploy_gate, "SessionLocal", async_sessionmaker(nowhere))
    try:
        with pytest.raises(OSError):
            await deploy_gate.check(get_settings())
    finally:
        await nowhere.dispose()


async def test_a_schema_the_image_disagrees_with_does_not_refuse_it(session, stamp_revision):
    """The schema check is the jobs', not the gate's (NEU-2656): a deploy is how an image that
    disagrees with the schema gets replaced, so the gate refusing over it would keep it."""
    stamp_revision("ffffffffffff")

    assert await deploy_gate.check(get_settings()) == 0
