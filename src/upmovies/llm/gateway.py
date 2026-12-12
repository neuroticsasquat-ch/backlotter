"""Which provider answers which stage, and one lifecycle over the clients that do it.

`run_link_stage` used to open a single `AnthropicClient` and pass it down, and that one
instance backed every call site in `run_link_ingest` — link and cluster then, and `resolve`
since. Per-stage providers
cannot be threaded through one client instance, which
is the structural reason this module exists rather than a settings lookup at each call site
(design §5.3). The two pipelines now take a gateway, and each stage resolves its own completer
from it.

Clients are pooled by **provider, not by stage**: the default configuration is every stage on
Anthropic, and that must stay one connection pool rather than one per stage. They are also built on
first use, so a stage nobody asks for costs nothing — a run whose resolution band stays empty
never builds the `resolve` client.

What lazy building does *not* buy is isolation. A stage resolves before its own per-item loop,
outside the `try` that isolates a failed chunk, so a `MissingCredentialError` propagates out of
the pipeline and the stages after it never run. That is the intended shape: §9's "a failing
provider means a failing chunk" is about a provider that answers badly, and a stage with no
credential is a configuration error to fail the run on, not a chunk to skip. In practice a run
should never reach that raise: `validate_stage_configuration` below runs at startup and refuses
the configuration there (NEU-981), leaving `_build`'s guard as the backstop for a settings
object assembled outside an entrypoint — a script, or a test.

`model` is deliberately *not* resolved here. It stays an explicit argument on both pipeline
signatures because `scripts/eval_cluster_diff.py`'s entire A/B mechanism is `--model X` then
`--model Y` against a fixed corpus; folding the model into the gateway would look like a deeper
module and force that harness to be rewritten instead of extended (design §5.3, §11).
"""

from collections.abc import Mapping
from contextlib import AsyncExitStack

from pydantic import SecretStr

from upmovies.config import Settings, secret_value
from upmovies.llm.anthropic import AnthropicClient, capabilities_for
from upmovies.llm.openai_compat import OpenAICompatClient
from upmovies.llm.pricing import rates_for
from upmovies.llm.registry import ANTHROPIC, DEEPINFRA, DEEPSEEK, PROVIDERS
from upmovies.llm.retry import DEFAULT_RETRY_POLICY, RetryPolicy
from upmovies.llm.types import CallLog, CallResult, Completer, Effort, Prompt

# The stages a provider can be configured for. Closed, and enforced as such further down the
# line — `ingest.llm_call` and `run_llm_usage` both check-constrain `stage` to the same set, so
# a stage added here and not there would resolve a provider for calls no telemetry row could
# name. (`ingest.runs.STAGE_KINDS` is a different, narrower list: it classifies the three
# stages the total-failure guard reads counters for, and `resolve` keeps none.) The check
# constraints also still allow one retired stage name (NEU-2686, `ingest/models.py`), so past
# rows stand.
#
# `resolve` is the closed-set person tiebreak (D-22), and it is the one stage that is *not*
# reached for every unit of its pass: the resolution pass is deterministic Python, and only
# the narrow band its scoring cannot separate is asked (D-21). A stage that answers ≤10% of
# mentions still needs its own priced, credentialled `(provider, model)` — the lazy build
# below is what keeps that from costing a deployment anything when the band stays empty.
STAGES: tuple[str, ...] = ("link", "cluster", "summarize", "resolve")


def stage_providers(settings: Settings) -> dict[str, str]:
    """Which provider each stage is configured for.

    Written out rather than resolved by `getattr(settings, f"{stage}_provider")`: the
    summarize stage reads `SUMMARY_PROVIDER`, so there is no name to compute, and an
    explicit map is what makes that mismatch visible instead of surprising."""
    return {
        "link": settings.link_provider,
        "cluster": settings.cluster_provider,
        "summarize": settings.summary_provider,
        "resolve": settings.resolve_provider,
    }


def stage_models(settings: Settings) -> dict[str, str]:
    """Which model each stage is *configured* for — what `pipeline_run` passes down, and so
    what boot validation prices.

    This does not make the gateway resolve models: `model` stays an explicit argument on both
    pipeline signatures, because `scripts/eval_cluster_diff.py`'s A/B mechanism is `--model X`
    then `--model Y` against a fixed corpus (design §5.3). An eval run passing a model these
    settings do not name therefore steps outside what was checked at boot — deliberately. Such
    a run is attended, and `rates_for` still raises on a pair with no entry."""
    return {
        "link": settings.link_model,
        "cluster": settings.cluster_model,
        "summarize": settings.summary_model,
        "resolve": settings.resolve_model,
    }


def stage_efforts(settings: Settings) -> dict[str, Effort | None]:
    """Which effort each stage is configured for, None where it is unset (NEU-3011, D-3011.3).

    Bound by the gateway rather than passed down like the model: an effort is a setting of the
    stage, not an axis an eval harness sweeps through the pipelines' arguments, and threading
    it through both pipelines would touch every stage and every fake completer. A harness that
    wants another effort sets it on a copy of the settings
    (`settings.model_copy(update={"link_effort": "low"})`)."""
    return {
        "link": settings.link_effort,
        "cluster": settings.cluster_effort,
        "summarize": settings.summary_effort,
        "resolve": settings.resolve_effort,
    }


class _EffortBoundCompleter:
    """An Anthropic client with a stage's effort bound to every call. Pooling stays per
    provider: this holds the shared client, it does not open another."""

    def __init__(self, client: AnthropicClient, effort: Effort):
        self._client = client
        self.effort: Effort = effort

    async def complete_call(self, *, model: str, prompt: Prompt, calls: CallLog) -> CallResult:
        return await self._client.complete_call(
            model=model, prompt=prompt, calls=calls, effort=self.effort
        )


class MissingCredentialError(RuntimeError):
    """A stage is configured for a provider whose API key is unset.

    Raised rather than resolved to Anthropic. There is no cross-provider fallback anywhere in
    the gateway (design §9): production is Anthropic for every stage regardless under the
    capability-only exit criterion, so falling back buys nothing — while during an eval run it
    would silently attribute one provider's latency, cost and coverage to another, which is the
    one failure mode the numbers afterwards cannot reveal."""


def credential_for(settings: Settings, provider: str) -> str | None:
    """The configured API key for `provider`, or None when it is unset **or empty**.

    Empty counts as unset because that is the container's normal state: the dev compose file
    passes `DEEPINFRA_API_KEY: "${DEEPINFRA_API_KEY:-}"`, so an unconfigured credential arrives
    as `""` rather than as an absent variable.

    Raises `KeyError` for a provider with no entry — the same discipline as `rates_for` and
    `base_url_for`, and the reason the offline scripts can share this resolver: they skip a
    provider they have no key for, while `Gateway` refuses to run a stage without one."""
    keys: dict[str, SecretStr | None] = {
        ANTHROPIC: settings.anthropic_api_key,
        DEEPINFRA: settings.deepinfra_api_key,
        DEEPSEEK: settings.deepseek_api_key,
    }
    return secret_value(keys[provider])


class StageConfigurationError(RuntimeError):
    """A stage is configured for a `(provider, model)` pair that cannot be served: no rates
    entry, no credential, or both.

    Raised at startup so a misconfiguration fails the container rather than the run (spec §7).
    The alternative is not "no error" but a *later* one — `rates_for` raises `KeyError` on an
    unknown pair by design, and the stages commit per item, so that `KeyError` lands partway
    through a nightly publish with earlier work already committed. Same class of guard as
    `TMDB_BASE_URL` being required for the app to boot at all."""


def validate_stage_configuration(settings: Settings) -> None:
    """Assert every stage's configured `(provider, model)` is priced and has a credential, and
    that a stage on Anthropic is not set to an effort its model refuses (NEU-3011). A stage on
    another provider ignores its effort, so its effort is not checked.

    Both halves are one check because they fail the same way: a stage that cannot be priced
    and a stage that cannot authenticate are each a `(provider, model)` this deployment
    cannot run, and neither should be discovered by running it.

    Every stage is checked and every fault reported together — a deploy that moves two stages
    at once should learn about both from one failed boot rather than from two."""
    providers = stage_providers(settings)
    models = stage_models(settings)
    efforts = stage_efforts(settings)
    problems: list[str] = []
    for stage in STAGES:
        provider, model, effort = providers[stage], models[stage], efforts[stage]
        try:
            rates_for(provider, model)
        except KeyError:
            problems.append(
                f"stage {stage!r} is configured for provider {provider!r} and model {model!r}, "
                f"which has no pricing entry — add one to `llm.pricing._RATES`"
            )
        else:
            # Only once priced: every priced Anthropic model has a capability entry (a test
            # pins it), so the lookup cannot miss here, and an unpriced one is reported above.
            if (
                provider == ANTHROPIC
                and effort is not None
                and effort not in capabilities_for(model).efforts
            ):
                problems.append(
                    f"stage {stage!r} is configured for effort {effort!r}, which Anthropic "
                    f"model {model!r} does not accept"
                )
        if credential_for(settings, provider) is None:
            problems.append(
                f"stage {stage!r} is configured for provider {provider!r} (model {model!r}) "
                f"but {provider.upper()}_API_KEY is unset"
            )
    if problems:
        raise StageConfigurationError(
            "LLM stage configuration is unusable:\n  " + "\n  ".join(problems)
        )


class Gateway:
    """Resolves a `Completer` per stage, and owns the clients it builds doing so.

        async with Gateway(settings) as gw:
            completer = gw.for_stage("cluster")

    `overrides` maps a stage to a provider for one run, winning over the configured settings.
    That is the axis an eval sweep varies; the model axis is the pipelines' own `model=`
    argument, untouched by this."""

    def __init__(
        self,
        settings: Settings,
        *,
        overrides: Mapping[str, str] | None = None,
        policy: RetryPolicy = DEFAULT_RETRY_POLICY,
    ):
        self._settings = settings
        self._policy = policy
        # Shared with `validate_stage_configuration`, deliberately: a boot check that read a
        # second copy of this map could pass while the gateway routes somewhere else.
        self._providers: dict[str, str] = stage_providers(settings)
        for stage, provider in (overrides or {}).items():
            # Both halves are validated here because both bypass the `Literal` that validates
            # the settings at boot. An override that is quietly ignored is worse than one that
            # is refused: the run measures the provider it was meant to replace, and reports
            # it under the name of the one that never ran.
            if stage not in self._providers:
                raise ValueError(
                    f"override for unknown stage {stage!r}: expected one of {', '.join(STAGES)}"
                )
            if provider not in PROVIDERS:
                raise ValueError(
                    f"override names unknown provider {provider!r}: "
                    f"expected one of {', '.join(PROVIDERS)}"
                )
            self._providers[stage] = provider
        self._efforts = stage_efforts(settings)
        self._clients: dict[str, Completer] = {}
        self._bound: dict[str, Completer] = {}
        self._stack = AsyncExitStack()
        self._closed = False

    async def __aenter__(self) -> "Gateway":
        return self

    async def __aexit__(self, *exc: object) -> None:
        # Flagged, not just unwound: without it a `for_stage` after exit would build a fresh
        # client onto an already-unwound stack — one nothing would ever close, handed back as
        # though the gateway were still open.
        self._closed = True
        await self._stack.aclose()

    def provider_for(self, stage: str) -> str:
        """Which provider answers `stage`.

        The telemetry rows need this as much as the call does: `rates_for` is keyed on
        `(provider, model)`, so a row that assumes the provider prices the call at another
        host's rates — and a cost comparison between two providers is then measuring the
        assumption."""
        try:
            return self._providers[stage]
        except KeyError:
            raise ValueError(
                f"unknown stage {stage!r}: expected one of {', '.join(STAGES)}"
            ) from None

    def for_stage(self, stage: str) -> Completer:
        """The completer bound to `stage`'s provider, built on first use and pooled by
        provider thereafter. Raises `MissingCredentialError` when that provider has no key.

        A stage on Anthropic with an effort set gets the pooled client with that effort bound
        to it (D-3011.3). A stage on any other provider gets the bare client and its effort is
        ignored, which is what lets an override or an env-only rollback move a stage off
        Anthropic with its effort left set."""
        if self._closed:
            raise RuntimeError("this Gateway is closed: its clients have already been released")
        provider = self.provider_for(stage)
        client = self._clients.get(provider)
        if client is None:
            client = self._clients[provider] = self._build(provider)
        effort = self._efforts[stage]
        if provider != ANTHROPIC or effort is None:
            return client
        bound = self._bound.get(stage)
        if bound is None:
            assert isinstance(client, AnthropicClient)
            bound = self._bound[stage] = _EffortBoundCompleter(client, effort)
        return bound

    def _build(self, provider: str) -> Completer:
        api_key = credential_for(self._settings, provider)
        if api_key is None:
            raise MissingCredentialError(
                f"a stage is configured for provider {provider!r} but "
                f"{provider.upper()}_API_KEY is unset"
            )
        client = (
            AnthropicClient(api_key=api_key, policy=self._policy)
            if provider == ANTHROPIC
            else OpenAICompatClient(provider=provider, api_key=api_key, policy=self._policy)
        )
        # Registered as a callback rather than entered as a context manager because clients
        # are built lazily, from a synchronous lookup. The stack still unwinds every one of
        # them on exit, including when an earlier close raises.
        self._stack.push_async_callback(client.aclose)
        return client
