"""Anthropic adapter: turns a neutral `Prompt` into a Messages API call and returns plain
data. Self-contained (no DB); mirrors the TMDB client's shape as an async context manager.

This module is the *only* place Anthropic's wire format appears. Callers hand it a `Prompt`
and never name `system` blocks, `cache_control` or assistant turns — see `types.Prompt` for
the contract that replaced them.

(The module-level `from anthropic import ...` below resolves to the SDK, not to this file:
Python 3 has no implicit relative imports, so `upmovies.llm.anthropic` does not shadow it.)"""

import time
from dataclasses import dataclass
from typing import Any, get_args

from anthropic import APIConnectionError, APIStatusError, AsyncAnthropic
from httpx2 import AsyncClient as AsyncHttpxClient

from upmovies.llm.retry import (
    DEFAULT_RETRY_POLICY,
    Attempts,
    Retry,
    RetryPolicy,
    call_with_retry,
    retry_for_status,
)
from upmovies.llm.types import (
    CallLog,
    CallResult,
    Effort,
    Prompt,
    RefusalError,
    UnsupportedPromptError,
    Usage,
)

_ALL_EFFORTS: frozenset[Effort] = frozenset(get_args(Effort))


@dataclass(frozen=True)
class ModelCapabilities:
    """What one Anthropic model accepts on the wire (NEU-3011, D-3011.1).

    Facts about this vendor's request shape, which is why they live here and not on the
    pricing entry: pricing is keyed on `(provider, model)` and shared by every provider.

    `prefill`: whether a trailing assistant turn is continued rather than answered with a 400.
    `efforts`: the `output_config.effort` values the model accepts; empty means the parameter
    itself is an error. `thinking_headroom`: tokens added to the stage's own ceiling on the
    wire, for the thinking the model does by default before it replies (D-3011.4). 0 for a model
    that does not think unless asked."""

    prefill: bool
    efforts: frozenset[Effort]
    thinking_headroom: int


# Checked 2026-12-12 against Anthropic's model migration guide; part 1 of
# `scripts/probe_claude_models.py` re-checks the prefill and effort columns against the API.
#
# The headroom of each current model is measured, not guessed (D-3011.5): twice the most
# thinking tokens seen across the probe's 40 calls for that model (4 stages x effort unset and
# `low` x 5 calls, link at a batch of 10), rounded up to the next power of two, and at least
# 1,024. Running a stage at a higher effort, or link at a larger batch, needs the probe re-run
# first; `ingest.llm_call.truncated` is what shows it was skipped.
_CAPABILITIES: dict[str, ModelCapabilities] = {
    "claude-haiku-4-5": ModelCapabilities(prefill=True, efforts=frozenset(), thinking_headroom=0),
    "claude-sonnet-4-6": ModelCapabilities(
        prefill=False,
        efforts=frozenset({"low", "medium", "high", "max"}),
        thinking_headroom=0,
    ),
    # Measured 2026-12-12 (`--headroom 16384`): most thinking seen was 1,569 tokens on Haiku 5.5
    # (cluster, effort unset), 684 on Sonnet 5.5 (cluster, unset) and 492 on Opus 5.5 (link,
    # unset).
    "claude-haiku-5-5": ModelCapabilities(
        prefill=False, efforts=_ALL_EFFORTS, thinking_headroom=4096
    ),
    "claude-sonnet-5-5": ModelCapabilities(
        prefill=False, efforts=_ALL_EFFORTS, thinking_headroom=2048
    ),
    "claude-opus-5-5": ModelCapabilities(
        prefill=False, efforts=_ALL_EFFORTS, thinking_headroom=1024
    ),
}


def capabilities_for(model: str) -> ModelCapabilities:
    """The wire capabilities of an Anthropic `model`. Raises `KeyError` on a model with no
    entry, the same discipline as `rates_for`: sending it a request shape nobody checked is
    how a prefill reaches a model that answers it with a 400."""
    try:
        return _CAPABILITIES[model]
    except KeyError:
        raise KeyError(
            f"no capability entry for Anthropic model {model!r}: add one to "
            f"`llm.anthropic._CAPABILITIES`"
        ) from None


class UnsupportedEffortError(ValueError):
    """An effort was asked of a model that does not accept it. Raised before anything is sent,
    so it is a configuration error rather than a call worth recording."""


def _to_wire(model: str, prompt: Prompt) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Realize the neutral contract in Anthropic's shape: the stable prefix becomes the one
    leading system block, marked for ephemeral caching, and the varying payload the user turn.

    The prefill is an allowlist (D-3011.2). Only a model whose entry says it continues a
    trailing assistant turn receives one. Every other model answers it with a 400, so for those
    the adapter does what `openai_compat._to_wire` does: it drops the prefill when the caller
    copes without it (`prefill_required=False`) and refuses the prompt when it does not.

    The `cache_control` marker is unconditional on purpose. Anthropic caches only above a
    prefix floor that differs per model, and silently no-ops below it — so deciding whether to
    mark would mean estimating token counts here, or worse, asking each builder to estimate its
    own, which is exactly the vendor knowledge the `Prompt` DTO exists to delete from them.
    Marking always is free when it no-ops and correct when a prefix grows past the floor.

    `prompt.json_object` has no counterpart here — Anthropic has no `response_format` — so it is
    ignored rather than approximated. The call sites' hand-rolled JSON extractors are what has
    always got them JSON out of this provider, and they stay."""
    system = [
        {"type": "text", "text": prompt.stable_prefix, "cache_control": {"type": "ephemeral"}}
    ]
    messages: list[dict[str, Any]] = [{"role": "user", "content": prompt.user}]
    if prompt.prefill is not None:
        if capabilities_for(model).prefill:
            messages.append({"role": "assistant", "content": prompt.prefill})
        elif prompt.prefill_required:
            raise UnsupportedPromptError(
                f"Anthropic model {model!r} rejects an assistant prefill, and this prompt marks "
                f"its prefill required"
            )
    return system, messages


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def _concat_text(blocks: list[Any]) -> str:
    """Concatenate the text of an Anthropic response's content blocks."""
    return "".join(block.text for block in blocks if block.type == "text")


def _thinking_tokens_from(resp: Any) -> int | None:
    """How many of the reply's output tokens were thinking, or None when the response does not
    break them out (a model that does not think reports no `output_tokens_details`)."""
    details = getattr(getattr(resp, "usage", None), "output_tokens_details", None)
    if details is None:
        return None
    return getattr(details, "thinking_tokens", None)


def _truncated_from(resp: Any, *, ceiling: int, headroom: int) -> bool | None:
    """Whether the reply ran past its ceiling, or None when the message does not say.

    Anthropic's `stop_reason: "max_tokens"` is the same predicate the OpenAI-compatible
    providers spell `finish_reason: "length"` — see `CallResult.truncated` for why the predicate
    is what gets stored rather than either spelling (NEU-1014).

    A model given thinking headroom has a second way to run past it (D-3011.4): the request
    allowed `ceiling + headroom`, so a visible reply longer than the stage's own `ceiling` ends
    on its own and is still too long. That reply is returned whole for the stage to parse; the
    flag says only that it went past the ceiling, as it would have without thinking."""
    reason = getattr(resp, "stop_reason", None)
    if reason is None:
        return None
    if reason == "max_tokens":
        return True
    thinking = _thinking_tokens_from(resp)
    if headroom > 0 and thinking is not None:
        return resp.usage.output_tokens - thinking > ceiling
    return False


def _refusal_category(resp: Any) -> str | None:
    details = getattr(resp, "stop_details", None)
    return getattr(details, "category", None)


def _classify(exc: BaseException) -> Retry | None:
    """Which SDK failures are worth another attempt. The status verdict is deferred to
    `retry_for_status` so it is literally the same judgement the OpenAI-compatible adapter
    makes — see `retry.py` for why sharing it, rather than matching it, is the point."""
    if isinstance(exc, APIStatusError):
        return retry_for_status(exc.status_code, exc.response.headers)
    if isinstance(exc, APIConnectionError):
        # Timeouts arrive as `APITimeoutError`, a subclass: the request never got an answer, so
        # nothing is known about whether it would fail again.
        return Retry()
    return None


class AnthropicClient:
    """Async context manager over `AsyncAnthropic`. Call surfaces: `complete`,
    `complete_with_usage`, and `complete_call` (the telemetry-bearing one)."""

    def __init__(
        self,
        api_key: str,
        *,
        policy: RetryPolicy = DEFAULT_RETRY_POLICY,
        http_client: AsyncHttpxClient | None = None,
    ):
        self._policy = policy
        # `max_retries=0` disables the SDK's own retry loop deliberately. It is a perfectly
        # good loop — it was this path's retry policy until now — but leaving it in place would
        # mean the two adapters retried under separately-configured policies that merely looked
        # alike, and a provider comparison would then be partly measuring the loops (spec §9).
        self._client = AsyncAnthropic(
            api_key=api_key,
            max_retries=0,
            timeout=policy.timeout,
            http_client=http_client,
        )

    async def __aenter__(self) -> "AnthropicClient":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Release the underlying connection pool. Separate from `__aexit__` because `Gateway`
        builds its clients lazily and so cannot enter them as context managers — it closes
        them by name instead (`llm/gateway.py`)."""
        await self._client.close()

    async def complete_call(
        self,
        *,
        model: str,
        prompt: Prompt,
        calls: CallLog,
        effort: Effort | None = None,
    ) -> CallResult:
        """One logical Messages call, recorded into `calls` and returned.

        A provider failure is recorded with `ok=False` and an `error_type` *before* the
        exception is re-raised, so the caller's failure handling is unchanged and the call
        still leaves a telemetry row. Timing spans the whole logical call, retries and their
        backoff included.

        `effort`, when set, is sent as `output_config.effort`; unset, the request carries no
        `output_config` and the model runs at its own default (D-3011.3). The gateway binds it
        per stage, so a pipeline never passes it. The `thinking` parameter is never sent.

        A refusal (`stop_reason: "refusal"`) is recorded as a failed call carrying the tokens
        it burned, then raised as `RefusalError` (D-3011.6). It is not retried, and it is never
        answered by another model: the adapter sends no `fallbacks`.

        A prompt, model or effort this adapter cannot serve is rejected before any of that — it
        never reached the provider, so it is a programming error rather than a call worth
        recording."""
        capabilities = capabilities_for(model)
        if effort is not None and effort not in capabilities.efforts:
            raise UnsupportedEffortError(
                f"Anthropic model {model!r} does not accept effort {effort!r}"
            )
        system, messages = _to_wire(model, prompt)
        extra: dict[str, Any] = {}
        if effort is not None:
            extra["output_config"] = {"effort": effort}
        attempts = Attempts()
        started = time.perf_counter()
        try:
            resp = await call_with_retry(
                # Deserialization happens inside the SDK call, and therefore inside the try, on
                # purpose: a 200 whose body doesn't validate is still a call that was made,
                # took time and cost tokens.
                lambda: self._client.messages.create(
                    model=model,
                    system=system,  # type: ignore[arg-type]
                    messages=messages,  # type: ignore[arg-type]
                    max_tokens=prompt.max_tokens + capabilities.thinking_headroom,
                    **extra,
                ),
                policy=self._policy,
                classify=_classify,
                attempts=attempts,
            )
            result = CallResult(
                text=_concat_text(resp.content),
                usage=Usage.from_sdk(resp.usage),
                latency_ms=_elapsed_ms(started),
                attempts=attempts.made,
                truncated=_truncated_from(
                    resp, ceiling=prompt.max_tokens, headroom=capabilities.thinking_headroom
                ),
                thinking_tokens=_thinking_tokens_from(resp),
            )
        except Exception as exc:
            calls.record(
                CallResult(
                    latency_ms=_elapsed_ms(started),
                    attempts=max(attempts.made, 1),
                    ok=False,
                    error_type=type(exc).__name__,
                )
            )
            raise
        if getattr(resp, "stop_reason", None) == "refusal":
            calls.record(
                CallResult(
                    usage=result.usage,
                    latency_ms=result.latency_ms,
                    attempts=result.attempts,
                    ok=False,
                    error_type=RefusalError.__name__,
                    thinking_tokens=result.thinking_tokens,
                )
            )
            raise RefusalError(_refusal_category(resp))
        return calls.record(result)

    async def complete_with_usage(self, *, model: str, prompt: Prompt) -> tuple[str, Usage]:
        """Like `complete` but also returns the call's token `Usage` (incl. cache reads/
        writes). The measurement harness uses this; pipeline stages use `complete_call`, which
        additionally records what `ingest.llm_call` needs."""
        result = await self.complete_call(model=model, prompt=prompt, calls=CallLog())
        return result.text, result.usage

    async def complete(self, *, model: str, prompt: Prompt) -> str:
        """One Messages call. Returns the concatenated text of the response content blocks."""
        text, _ = await self.complete_with_usage(model=model, prompt=prompt)
        return text
