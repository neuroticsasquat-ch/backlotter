"""`upmovies.llm.offline` — the provider assumption the offline harnesses make (NEU-983).

Every `validate_*` / `diagnose_*` script opens an `AnthropicClient` directly and passes it a
model read from settings. These pin the two halves of making that assumption visible: refuse
when it is false, label the run when it is true."""

import pytest

from upmovies.config import Settings
from upmovies.llm import CallResult, Usage, rates_for
from upmovies.llm.offline import (
    nearest_rank,
    require_anthropic_stage,
    resolve_arm,
    stage_label,
    summarize_calls,
)

_BASE = {
    "DATABASE_URL": "postgresql+asyncpg://u:p@h/db",
    "ADMIN_TOKEN": "t",
    "TMDB_BASE_URL": "http://tmdb-proxy:8000/3",
    "ANTHROPIC_API_KEY": "t",
}


def _settings(**overrides) -> Settings:
    return Settings(**{**_BASE, **overrides})  # type: ignore[arg-type]


def test_a_stage_configured_for_anthropic_is_allowed():
    require_anthropic_stage(_settings(), "cluster")


def test_an_allowed_run_announces_what_it_verified_on_stderr(capsys):
    """The run worth labelling is the one that succeeds — that is the one whose number gets
    saved and read back later. On stderr so a redirected stdout stays parseable."""
    require_anthropic_stage(_settings(), "cluster")
    captured = capsys.readouterr()
    assert "provider=anthropic model=claude-sonnet-4-6" in captured.err
    assert captured.out == ""


def test_a_stage_configured_elsewhere_exits_rather_than_calling_anthropic():
    """What this prevents is not an exception — it is an Anthropic API error about an
    unrecognized model id, which reads as a broken script rather than as a configuration the
    script cannot serve."""
    settings = _settings(
        CLUSTER_PROVIDER="deepinfra",
        CLUSTER_MODEL="deepseek-ai/DeepSeek-V4-Pro",
        DEEPINFRA_API_KEY="k",
    )
    with pytest.raises(SystemExit) as exc:
        require_anthropic_stage(settings, "cluster")
    assert exc.value.code != 0


def test_the_refusal_names_the_stage_the_provider_the_model_and_the_way_out(capsys):
    settings = _settings(
        CLUSTER_PROVIDER="deepinfra",
        CLUSTER_MODEL="deepseek-ai/DeepSeek-V4-Pro",
        DEEPINFRA_API_KEY="k",
    )
    with pytest.raises(SystemExit):
        require_anthropic_stage(settings, "cluster")
    err = capsys.readouterr().err
    assert "cluster" in err
    assert "deepinfra" in err
    assert "deepseek-ai/DeepSeek-V4-Pro" in err
    # A reader who has just been refused should not have to go and find which env var to set.
    assert "CLUSTER_PROVIDER" in err


def test_the_summarize_stage_reads_the_summary_prefixed_settings():
    """`summarize` is the stage whose settings are spelled `SUMMARY_*`. Resolving it by
    `f"{stage}_provider"` would silently miss, so this must go through `stage_providers`."""
    settings = _settings(SUMMARY_PROVIDER="deepinfra", DEEPINFRA_API_KEY="k")
    with pytest.raises(SystemExit):
        require_anthropic_stage(settings, "summarize")


def test_stage_label_names_both_axes():
    """What makes a saved eval artifact self-describing. A bare `model=` cannot say which host
    answered, and two providers serving the same weights are not the same measurement."""
    assert stage_label(_settings(), "cluster") == "provider=anthropic model=claude-sonnet-4-6"


def test_stage_label_reflects_an_overridden_stage():
    settings = _settings(
        LINK_PROVIDER="deepinfra",
        LINK_MODEL="deepseek-ai/DeepSeek-V4-Flash",
        DEEPINFRA_API_KEY="k",
    )
    assert stage_label(settings, "link") == "provider=deepinfra model=deepseek-ai/DeepSeek-V4-Flash"


def test_an_unknown_stage_is_a_programming_error():
    with pytest.raises(KeyError):
        require_anthropic_stage(_settings(), "nonesuch")


def test_offline_helpers_are_not_reachable_from_the_service():
    """A guard about eval tooling has no business in a request path. Pinned rather than trusted:
    the module is easy to import from anywhere once it exists."""
    import subprocess

    hits = subprocess.run(
        ["grep", "-rn", "llm.offline", "src/upmovies/routers", "src/upmovies/main.py"],
        capture_output=True,
        text=True,
    )
    assert hits.stdout == ""


# --- the provider axis (NEU-3012) ---------------------------------------------------------


def test_resolve_arm_returns_the_given_pair():
    arm = resolve_arm(_settings(), "link", "deepinfra", "deepseek-ai/DeepSeek-V4-Flash")
    assert (arm.provider, arm.model) == ("deepinfra", "deepseek-ai/DeepSeek-V4-Flash")
    # The gateway binds an effort only to an Anthropic stage, so another provider runs at none.
    assert arm.label() == "provider=deepinfra model=deepseek-ai/DeepSeek-V4-Flash effort=unset"


def test_resolve_arm_labels_an_anthropic_arm_with_the_configured_effort():
    arm = resolve_arm(_settings(LINK_EFFORT="low"), "link", "anthropic", "claude-haiku-5-5")
    assert arm.label() == "provider=anthropic model=claude-haiku-5-5 effort=low"


def test_resolve_arm_without_an_arm_announces_an_anthropic_stage(capsys):
    arm = resolve_arm(_settings(), "cluster", None, None)
    assert (arm.provider, arm.model) == ("anthropic", "claude-sonnet-4-6")
    assert "provider=anthropic model=claude-sonnet-4-6" in capsys.readouterr().err


def test_resolve_arm_without_an_arm_refuses_a_stage_configured_elsewhere():
    settings = _settings(SUMMARY_PROVIDER="deepinfra", DEEPINFRA_API_KEY="k")
    with pytest.raises(SystemExit) as exc:
        resolve_arm(settings, "summarize", None, None)
    assert exc.value.code == 2


@pytest.mark.parametrize(
    ("provider", "model"),
    [
        ("deepinfra", None),
        (None, "claude-haiku-5-5"),
        ("nonesuch", "claude-haiku-5-5"),
        ("anthropic", "claude-unpriced-9"),
    ],
    ids=["provider-alone", "model-alone", "unknown-provider", "unpriced-pair"],
)
def test_resolve_arm_exits_2_on_an_arm_it_cannot_run(provider, model):
    with pytest.raises(SystemExit) as exc:
        resolve_arm(_settings(), "link", provider, model)
    assert exc.value.code == 2


def test_a_failed_call_counts_as_not_parsed():
    summary = summarize_calls(
        [
            CallResult(text="ok", latency_ms=100, parse_ok=True),
            CallResult(ok=False, error_type="APIError", latency_ms=9_000),
        ],
        rates_for("anthropic", "claude-sonnet-5-5"),
    )
    assert (summary.calls, summary.failed, summary.parse_ok) == (2, 1, 1)
    assert summary.parse_ok_rate == 0.5


def test_latency_percentiles_are_nearest_rank_over_the_calls_that_returned():
    results = [CallResult(latency_ms=ms, parse_ok=True) for ms in range(10, 210, 10)]
    results.append(CallResult(ok=False, latency_ms=99_999))
    summary = summarize_calls(results, rates_for("anthropic", "claude-sonnet-5-5"))
    assert (summary.p50_ms, summary.p95_ms) == (100, 190)
    assert nearest_rank([], 50) is None


def test_cost_is_summed_per_call_so_a_long_haiku_prompt_takes_the_long_card():
    """Haiku 5.5 picks its rate card per request. Pricing the summed usage would put both calls
    on the long card, since together they are over the threshold."""
    rates = rates_for("anthropic", "claude-haiku-5-5")
    long_call = CallResult(usage=Usage(input_tokens=150_000, output_tokens=1_000))
    short_call = CallResult(usage=Usage(input_tokens=60_000, output_tokens=1_000))
    summary = summarize_calls([long_call, short_call], rates)
    long_cost = 150_000 * 0.50 / 1e6 + 1_000 * 2.50 / 1e6
    short_cost = 60_000 * 0.10 / 1e6 + 1_000 * 0.50 / 1e6
    assert summary.cost_usd == pytest.approx(long_cost + short_cost)
