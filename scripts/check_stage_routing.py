"""Prove a container's LLM stage routing with one real call per stage (NEU-3013, D-3013.4).

A compose fallback is a seed, not production's value: Coolify stores each variable in its
own UI, per resource, and the API and the worker each hold a copy (`AGENTS.md`, *The worker
resource*). So the only way to know where a running container sends each stage is to ask that
container. This reads its settings, runs the same boot check the entrypoints run, prints the
`(provider, model, effort)` each stage resolves to, and makes one trivial call per stage
through the gateway.

Every stage is called, not only the ones a change moved: the same command then proves the
other provider's key still works, and proves a rollback. A run costs under a cent.

It opens no database session and writes no `ingest.llm_call` row, and it never prints a key.
A call that raises is printed with its error type and the remaining stages still run. Exits
0 only when every stage's call is ok. Run it in either production container:

    docker exec <container> python scripts/check_stage_routing.py

or locally with `task shell`, against whatever `.env` routes.
"""

import asyncio
import sys
from collections.abc import AsyncIterator
from dataclasses import dataclass

from upmovies.config import Settings, get_settings
from upmovies.llm.gateway import (
    STAGES,
    Gateway,
    stage_efforts,
    stage_models,
    validate_stage_configuration,
)
from upmovies.llm.pricing import price, rates_for
from upmovies.llm.types import CallLog, Effort, Prompt, StageGateway

# Trivial on purpose: what is proved is the route — the credential, the model id, the effort
# the model accepts — not the stage's quality, which its own scripts measure. The ceiling is
# well above a one-word reply because the DeepInfra models reason before answering and those
# tokens count against it; an Anthropic model gets its thinking headroom on top.
_PROMPT = Prompt(
    stable_prefix="This is a connectivity check. Answer as briefly as possible.",
    user="Reply with the word ok.",
    max_tokens=512,
)


@dataclass(frozen=True)
class StageCheck:
    stage: str
    provider: str
    model: str
    effort: Effort | None
    ok: bool
    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    error_type: str | None = None


async def check_stages(settings: Settings, gateway: StageGateway) -> AsyncIterator[StageCheck]:
    """One call per stage, in `STAGES` order, each yielded as it finishes so a slow or retrying
    call does not hold back the lines before it. A stage whose call raises is yielded as failed
    and the rest still run, so one bad credential does not hide the state of the others. Only
    the exception's type is kept: a provider's message can echo a request, and a key with it."""
    models = stage_models(settings)
    efforts = stage_efforts(settings)
    for stage in STAGES:
        provider, model, effort = gateway.provider_for(stage), models[stage], efforts[stage]
        try:
            result = await gateway.for_stage(stage).complete_call(
                model=model, prompt=_PROMPT, calls=CallLog()
            )
            cost = price(result.usage, rates_for(provider, model), batch=False)
        except Exception as exc:
            yield StageCheck(stage, provider, model, effort, ok=False, error_type=type(exc).__name__)
            continue
        yield StageCheck(
            stage,
            provider,
            model,
            effort,
            ok=result.ok,
            latency_ms=result.latency_ms,
            input_tokens=result.usage.input_tokens,
            output_tokens=result.usage.output_tokens,
            cost_usd=cost,
            error_type=result.error_type,
        )


def format_line(check: StageCheck) -> str:
    effort = check.effort or "unset"
    head = f"{check.stage:<10} {check.provider:<10} {check.model:<32} effort={effort:<6}"
    if not check.ok:
        return f"{head} FAILED {check.error_type}"
    return (
        f"{head} ok {check.latency_ms}ms "
        f"in={check.input_tokens} out={check.output_tokens} ${check.cost_usd:.5f}"
    )


async def main() -> int:
    settings = get_settings()
    validate_stage_configuration(settings)
    all_ok = True
    async with Gateway(settings) as gateway:
        async for check in check_stages(settings, gateway):
            print(format_line(check), flush=True)
            all_ok = all_ok and check.ok
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
