"""The provider assumption the offline harnesses make, made explicit (NEU-983).

The `validate_*` and `diagnose_*` scripts each open an `AnthropicClient` directly and pass it a
model read from settings — `settings.cluster_model`, `settings.link_model` and so on. That was
unambiguous while every stage was Anthropic. It stopped being so when production moved to
DeepInfra (ADR-0012), and it leaves two hazards that want two different answers.

**A stage configured elsewhere.** `settings.cluster_model` is a DeepInfra model id in any
environment carrying the production values. Sending it to Anthropic fails — but it fails as an
API error about an unrecognized model, which reads as a broken script rather than as a
configuration the script cannot serve. `require_anthropic_stage` turns that into a refusal that
names the way out.

**A stage that really is Anthropic.** The subtler one, and why this module is not only a guard.
Run a validator in a dev container — where the compose file pins the four providers to
`anthropic` and sets no model vars — and it scores `claude-sonnet-4-6` quite happily while
production clusters on V4-Pro. Nothing is broken; the number is correct, and correct about a
model nobody is running. `stage_label` exists so that number arrives attached to what produced
it, and so a saved artifact cannot be misfiled later.

**Why this lives in `upmovies.llm` rather than in `scripts/`.** Not because the service uses it —
it must not, and a test pins that. Because `python scripts/foo.py` puts `scripts/` on `sys.path`
rather than the repo root, so a helper module *inside* `scripts/` is not importable by the very
scripts that need it, while `upmovies` is installed and imports from anywhere.

**The provider axis (NEU-3012).** `resolve_arm` is what the three validators take instead of
reading settings: a `--provider` and `--model` given together name the arm, resolved through
`Gateway(settings, overrides=...)`; with neither, `require_anthropic_stage` decides as it always
did. `summarize_calls` and `CallRecorder` are what every benchmark run reports and keeps, so the
four scripts that run arms report and keep the same things."""

import argparse
import gzip
import json
import math
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, NoReturn, TextIO

from upmovies.config import Settings
from upmovies.llm.gateway import stage_efforts, stage_models, stage_providers
from upmovies.llm.pricing import Rates, price, rates_for
from upmovies.llm.registry import ANTHROPIC, PROVIDERS
from upmovies.llm.types import CallResult, Usage

# Which env var moves each stage. Spelled out rather than computed for the same reason
# `stage_providers` is: `summarize` reads `SUMMARY_PROVIDER`, so there is no name to derive.
_PROVIDER_ENV = {
    "link": "LINK_PROVIDER",
    "cluster": "CLUSTER_PROVIDER",
    "summarize": "SUMMARY_PROVIDER",
}


def stage_label(settings: Settings, stage: str) -> str:
    """`provider=… model=…` for `stage`, for a harness's header line.

    Both axes, always. A bare `model=` cannot say which host answered, and two providers serving
    the same open weights at different prices are not the same measurement — the premise
    `pricing._RATES` is keyed on."""
    return f"provider={stage_providers(settings)[stage]} model={stage_models(settings)[stage]}"


def require_anthropic_stage(settings: Settings, stage: str) -> None:
    """Exit unless `stage` is configured for Anthropic; announce the pair when it is.

    `SystemExit` rather than a raised error because every caller is a CLI, where a traceback
    buries the one line the reader needs. `KeyError` for an unknown stage, which is a caller bug
    rather than a configuration anyone can fix."""
    provider = stage_providers(settings)[stage]
    model = stage_models(settings)[stage]
    if provider == ANTHROPIC:
        # Announced on **stderr** so a stdout being redirected into a file or a diff stays
        # exactly as it was. Unconditional: the run worth labelling is the one that succeeds,
        # because that is the one whose number gets saved.
        print(f"[{stage}] {stage_label(settings, stage)}", file=sys.stderr)
        return
    print(
        f"refusing to run: stage {stage!r} is configured for provider {provider!r} "
        f"(model {model!r}), and this script speaks only to Anthropic.\n"
        f"Sending that model id to Anthropic would fail as an unrecognized model.\n"
        f"Set {_PROVIDER_ENV[stage]}=anthropic (and the matching *_MODEL) for this run, or add "
        f"the --provider axis (NEU-983).",
        file=sys.stderr,
    )
    raise SystemExit(2)


@dataclass(frozen=True)
class Arm:
    """One `(provider, model)` a validator runs a stage on, and the effort it runs at.

    `effort` is what the call is actually sent with: the stage's configured effort on
    Anthropic, None elsewhere, because the gateway binds an effort only to an Anthropic stage."""

    stage: str
    provider: str
    model: str
    effort: str | None

    @property
    def rates(self) -> Rates:
        return rates_for(self.provider, self.model)

    def label(self) -> str:
        """`provider=… model=… effort=…`, the first line every benchmark run prints."""
        return f"provider={self.provider} model={self.model} effort={self.effort or 'unset'}"


def _refuse(message: str) -> NoReturn:
    print(f"refusing to run: {message}", file=sys.stderr)
    raise SystemExit(2)


def resolve_arm(settings: Settings, stage: str, provider: str | None, model: str | None) -> Arm:
    """The arm a validator runs `stage` on (NEU-3012, D-3012.1).

    `provider` and `model` come together or not at all. With neither, the stage's configured
    pair, behind `require_anthropic_stage` as before. With both, the pair as given, provided
    the registry knows the provider and `rates_for` prices the pair: a run whose cost cannot be
    computed is a run whose cost column would be wrong. Every refusal exits with status 2."""
    if (provider is None) != (model is None):
        _refuse("--provider and --model are given together or not at all")
    if provider is None or model is None:
        require_anthropic_stage(settings, stage)
        provider, model = stage_providers(settings)[stage], stage_models(settings)[stage]
    elif provider not in PROVIDERS:
        _refuse(f"unknown provider {provider!r}: expected one of {', '.join(PROVIDERS)}")
    # Checked on the configured pair too: an unpriced one would fail at the first call summary,
    # after that run's calls were paid for.
    try:
        rates_for(provider, model)
    except KeyError:
        _refuse(f"provider {provider!r} and model {model!r} have no pricing entry")
    effort = stage_efforts(settings)[stage] if provider == ANTHROPIC else None
    return Arm(stage=stage, provider=provider, model=model, effort=effort)


def add_arm_arguments(parser: argparse.ArgumentParser) -> None:
    """`--provider`, `--model`, `--repeats` and `--raw`, the same on every validator."""
    parser.add_argument("--provider", help="run the stage on this provider (with --model)")
    parser.add_argument("--model", help="run the stage on this model (with --provider)")
    parser.add_argument("--repeats", type=int, default=1, help="score the fixture N times")
    parser.add_argument(
        "--raw", help="write every call to this JSONL (gzipped if the name ends .gz)"
    )


def nearest_rank(values: Sequence[int], pct: float) -> int | None:
    """The nearest-rank percentile of `values`, None when there are none."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(math.ceil(pct / 100 * len(ordered)), 1) - 1]


@dataclass(frozen=True)
class CallSummary:
    """What one run's calls cost and how they went (D-3012.2)."""

    calls: int
    failed: int
    parse_ok: int
    truncated: int
    p50_ms: int | None
    p95_ms: int | None
    usage: Usage
    thinking_tokens: int
    cost_usd: float

    @property
    def parse_ok_rate(self) -> float:
        return self.parse_ok / self.calls if self.calls else 0.0

    @property
    def truncated_rate(self) -> float:
        return self.truncated / self.calls if self.calls else 0.0

    def format(self) -> str:
        p50 = "n/a" if self.p50_ms is None else str(self.p50_ms)
        p95 = "n/a" if self.p95_ms is None else str(self.p95_ms)
        u = self.usage
        return "\n".join(
            [
                f"calls={self.calls} failed={self.failed} "
                f"parse_ok={self.parse_ok_rate:.3f} truncated={self.truncated_rate:.3f} "
                f"latency_ms p50={p50} p95={p95}",
                f"tokens: input={u.input_tokens} cache_read={u.cache_read_input_tokens} "
                f"cache_write={u.cache_creation_input_tokens} output={u.output_tokens} "
                f"thinking={self.thinking_tokens}",
                f"cost=${self.cost_usd:.4f}",
            ]
        )


def summarize_calls(results: Iterable[CallResult], rates: Rates) -> CallSummary:
    """Summarize one run's calls.

    A failed call counts against the `parse_ok` rate (D-3012.3): it is a call whose stories
    production would not have published. It is not a parse failure (CONTEXT.md, *Refusal*): its
    own `parse_ok` stays None, and the rate is the calls that parsed over every call made.
    Latency percentiles are over the calls that returned. Cost is summed per call, never priced
    off summed usage, because a long-prompt rate card is chosen per request (`pricing.price`)."""
    results = list(results)
    returned = [r.latency_ms for r in results if r.ok]
    return CallSummary(
        calls=len(results),
        failed=sum(not r.ok for r in results),
        parse_ok=sum(r.parse_ok is True for r in results),
        truncated=sum(r.truncated is True for r in results),
        p50_ms=nearest_rank(returned, 50),
        p95_ms=nearest_rank(returned, 95),
        usage=sum((r.usage for r in results), Usage()),
        thinking_tokens=sum(r.thinking_tokens or 0 for r in results),
        cost_usd=sum(price(r.usage, rates, batch=False) for r in results),
    )


def call_row(result: CallResult, rates: Rates) -> dict[str, Any]:
    """The fields one call is kept with in a `--raw` file. The prompt is not one of them: it
    is feed text, and the earlier replays did not commit theirs either."""
    u = result.usage
    return {
        "ok": result.ok,
        "error_type": result.error_type,
        "parse_ok": result.parse_ok,
        "truncated": result.truncated,
        "latency_ms": result.latency_ms,
        "attempts": result.attempts,
        "input_tokens": u.input_tokens,
        "output_tokens": u.output_tokens,
        "cache_read_input_tokens": u.cache_read_input_tokens,
        "cache_creation_input_tokens": u.cache_creation_input_tokens,
        "thinking_tokens": result.thinking_tokens,
        "cost_usd": price(u, rates, batch=False),
        "text": result.text if result.ok else None,
    }


@dataclass(frozen=True)
class KeyedCall:
    run: int
    position: int
    keys: tuple[str, ...]
    result: CallResult


class CallRecorder:
    """Every call of an arm's runs, each with the fixture keys it covered.

    The validators each ran a `CallLog` per call and dropped it. This keeps them, in the order
    they were made, so a run can be summarized and its replies written beside the doc."""

    def __init__(self, arm: Arm) -> None:
        self.arm = arm
        self._calls: list[KeyedCall] = []
        self._made: dict[int, int] = {}

    def add(self, run: int, keys: Iterable[str], results: Iterable[CallResult]) -> None:
        keys = tuple(keys)
        for result in results:
            self._made[run] = position = self._made.get(run, 0) + 1
            self._calls.append(KeyedCall(run, position, keys, result))

    def results(self, run: int) -> list[CallResult]:
        return [c.result for c in self._calls if c.run == run]

    def summary(self, run: int) -> CallSummary:
        return summarize_calls(self.results(run), self.arm.rates)

    def write_raw(self, path: str) -> None:
        rates = self.arm.rates
        with open_text(path, write=True) as fh:
            for c in self._calls:
                row = {"run": c.run, "position": c.position, "keys": list(c.keys)}
                fh.write(json.dumps({**row, **call_row(c.result, rates)}) + "\n")


def open_text(path: str, *, write: bool) -> TextIO:
    """Open a replies file as text, gzipped when its name ends `.gz`."""
    if path.endswith(".gz"):
        return gzip.open(path, "wt" if write else "rt")
    return open(path, "w" if write else "r")
