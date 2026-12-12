from decimal import Decimal

from sqlalchemy import select

from upmovies.ingest import runs
from upmovies.ingest.models import LLMCall, RunLLMUsage
from upmovies.llm import CallResult, Usage
from upmovies.llm.pricing import HAIKU_4_5, HAIKU_5_5, price


async def _record_calls(session, run_id, *, stage="link", model="claude-haiku-4-5", usages):
    """Write the call rows a stage writes before its usage row: the stage's cost is their sum."""
    await runs.record_llm_calls(
        session,
        run_id,
        stage=stage,
        provider="anthropic",
        model=model,
        results=[CallResult(usage=u) for u in usages],
    )


async def test_record_llm_usage_inserts_priced_row(session):
    run_id = await runs.create_run(session, kind="link")
    usage = Usage(
        input_tokens=1_000_000,
        output_tokens=1_000_000,
        cache_read_input_tokens=0,
        cache_creation_input_tokens=0,
    )
    await _record_calls(session, run_id, usages=[usage])
    await runs.record_llm_usage(
        session,
        run_id,
        stage="link",
        provider="anthropic",
        model="claude-haiku-4-5",
        usage=usage,
    )
    await session.commit()

    row = (
        await session.execute(
            select(RunLLMUsage).where(RunLLMUsage.run_id == run_id),
            execution_options={"populate_existing": True},
        )
    ).scalar_one()
    assert row.stage == "link"
    assert row.model == "claude-haiku-4-5"
    assert row.batched is False
    assert row.input_tokens == 1_000_000
    assert row.output_tokens == 1_000_000
    # full-rate price: $1/Mtok in + $5/Mtok out = $6.000000
    assert row.cost_usd == Decimal("6.000000")
    assert float(row.cost_usd) == price(usage, HAIKU_4_5, batch=False)


async def test_record_llm_usage_never_writes_batched_true(session):
    """The Message Batches path is gone (ADR-0005), so every new row is sequential and
    priced at full rates — there is no longer any way to record a discounted row."""
    run_id = await runs.create_run(session, kind="link")
    usage = Usage(input_tokens=1_000_000, output_tokens=1_000_000)
    await _record_calls(session, run_id, usages=[usage])
    await runs.record_llm_usage(
        session,
        run_id,
        stage="link",
        provider="anthropic",
        model="claude-haiku-4-5",
        usage=usage,
    )
    await session.commit()
    row = (
        await session.execute(select(RunLLMUsage).where(RunLLMUsage.run_id == run_id))
    ).scalar_one()
    assert row.batched is False
    assert row.cost_usd == Decimal("6.000000")  # full rate, not the halved batch price


async def test_record_llm_usage_upserts_on_run_stage(session):
    run_id = await runs.create_run(session, kind="link")
    await runs.record_llm_usage(
        session,
        run_id,
        stage="link",
        provider="anthropic",
        model="claude-haiku-4-5",
        usage=Usage(input_tokens=10),
    )
    await session.commit()
    # second call for the same (run, stage) overwrites, not duplicates
    await runs.record_llm_usage(
        session,
        run_id,
        stage="link",
        provider="anthropic",
        model="claude-haiku-4-5",
        usage=Usage(input_tokens=99),
    )
    await session.commit()

    rows = (
        (
            await session.execute(
                select(RunLLMUsage).where(RunLLMUsage.run_id == run_id),
                execution_options={"populate_existing": True},
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1
    assert rows[0].input_tokens == 99


async def test_record_llm_usage_two_stages_two_rows(session):
    run_id = await runs.create_run(session, kind="link")
    await runs.record_llm_usage(
        session, run_id, stage="link", provider="anthropic", model="claude-haiku-4-5", usage=Usage()
    )
    await runs.record_llm_usage(
        session,
        run_id,
        stage="cluster",
        provider="anthropic",
        model="claude-sonnet-4-6",
        usage=Usage(),
    )
    await session.commit()
    rows = (
        (await session.execute(select(RunLLMUsage).where(RunLLMUsage.run_id == run_id)))
        .scalars()
        .all()
    )
    assert {r.stage for r in rows} == {"link", "cluster"}


async def test_a_stages_cost_is_the_sum_of_its_call_rows(session):
    """NEU-3011, D-3011.7: Haiku 5.5 chooses its rate card per request, so one call over the
    100,000-token threshold and one under price on different cards, and the stage's cost is
    what its call rows say rather than the summed usage priced on either card."""
    run_id = await runs.create_run(session, kind="link")
    under = Usage(input_tokens=90_000, output_tokens=1_000)
    over = Usage(input_tokens=110_000, output_tokens=1_000)
    await _record_calls(session, run_id, model="claude-haiku-5-5", usages=[under, over])
    # Another stage's rows must not leak into this one's sum.
    await _record_calls(session, run_id, stage="cluster", usages=[under])
    await runs.record_llm_usage(
        session,
        run_id,
        stage="link",
        provider="anthropic",
        model="claude-haiku-5-5",
        usage=under + over,
    )
    await session.commit()

    row = (
        await session.execute(
            select(RunLLMUsage).where(RunLLMUsage.run_id == run_id, RunLLMUsage.stage == "link"),
            execution_options={"populate_existing": True},
        )
    ).scalar_one()
    calls = (
        await session.execute(
            select(LLMCall.cost_usd).where(LLMCall.run_id == run_id, LLMCall.stage == "link")
        )
    ).scalars()
    assert row.cost_usd == sum(calls, Decimal(0))
    # $0.0095 under the threshold + $0.0575 over it.
    assert row.cost_usd == Decimal("0.067000")
    assert row.cost_usd != Decimal(str(round(price(under + over, HAIKU_5_5, batch=False), 6)))
    assert row.input_tokens == 200_000


async def test_a_stage_with_no_call_rows_costs_nothing(session):
    run_id = await runs.create_run(session, kind="link")
    await runs.record_llm_usage(
        session, run_id, stage="link", provider="anthropic", model="claude-haiku-4-5", usage=Usage()
    )
    await session.commit()
    row = (
        await session.execute(select(RunLLMUsage).where(RunLLMUsage.run_id == run_id))
    ).scalar_one()
    assert row.cost_usd == Decimal("0")
